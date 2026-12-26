<script setup>
import { reactive, watch } from 'vue'
import { X, Settings2 } from 'lucide-vue-next'
import { api } from '../api'

const props = defineProps({
  open: Boolean,
  current: Object,
})
const emit = defineEmits(['close', 'saved'])

const form = reactive({
  llm_provider: 'local',
  openai_base_url: 'https://api.openai.com/v1',
  openai_model: 'gpt-4o-mini',
  openai_api_key: '',
  gemini_model: 'gemini-2.0-flash',
  gemini_api_key: '',
  embedding_provider: 'local',
})

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen && props.current) {
      form.llm_provider = props.current.llm_provider || 'local'
      form.openai_base_url = props.current.openai_base_url || 'https://api.openai.com/v1'
      form.openai_model = props.current.openai_model || 'gpt-4o-mini'
      form.gemini_model = props.current.gemini_model || 'gemini-2.0-flash'
      form.embedding_provider = props.current.embedding_provider || 'local'
      form.openai_api_key = ''
      form.gemini_api_key = ''
    }
  }
)

async function save() {
  const payload = { ...form }
  if (!payload.openai_api_key) delete payload.openai_api_key
  if (!payload.gemini_api_key) delete payload.gemini_api_key
  const updated = await api.updateSettings(payload)
  emit('saved', updated)
  emit('close')
}
</script>

<template>
  <div v-if="open" class="modal-backdrop" @click.self="emit('close')">
    <div class="modal-panel">
      <div class="space-between">
        <div class="row">
          <Settings2 :size="18" style="color: var(--accent)" />
          <h2 style="margin: 0; font-size: 16px">Model &amp; Embedding Settings</h2>
        </div>
        <button class="btn btn-sm btn-ghost" @click="emit('close')"><X :size="16" /></button>
      </div>

      <p style="margin: 0; font-size: 12.5px; color: var(--text-muted)">
        Works out of the box in <strong>Local Extractive Mode</strong>. Add Gemini, OpenAI, or a local Ollama
        endpoint (<code>http://localhost:11434/v1</code>) for full LLM synthesis.
      </p>

      <div>
        <div class="section-label">LLM Provider</div>
        <select v-model="form.llm_provider" class="select">
          <option value="local">Local Extractive Mode (no API key needed)</option>
          <option value="gemini">Google Gemini API</option>
          <option value="openai">OpenAI / Compatible (Ollama, Groq, OpenRouter)</option>
        </select>
      </div>

      <template v-if="form.llm_provider === 'gemini'">
        <div>
          <div class="section-label">Gemini Model</div>
          <input v-model="form.gemini_model" class="input mono" placeholder="gemini-2.0-flash" />
        </div>
        <div>
          <div class="section-label">
            Gemini API Key
            <span v-if="current?.gemini_key_set" style="color: var(--emerald)">(already set)</span>
          </div>
          <input v-model="form.gemini_api_key" type="password" class="input mono" placeholder="AIza..." />
        </div>
      </template>

      <template v-if="form.llm_provider === 'openai'">
        <div>
          <div class="section-label">Base URL</div>
          <input v-model="form.openai_base_url" class="input mono" placeholder="https://api.openai.com/v1" />
        </div>
        <div>
          <div class="section-label">Model</div>
          <input v-model="form.openai_model" class="input mono" placeholder="gpt-4o-mini" />
        </div>
        <div>
          <div class="section-label">
            API Key
            <span v-if="current?.openai_key_set" style="color: var(--emerald)">(already set)</span>
          </div>
          <input v-model="form.openai_api_key" type="password" class="input mono" placeholder="sk-... (optional for Ollama)" />
        </div>
      </template>

      <div>
        <div class="section-label">Embedding Provider (applies on next re-index)</div>
        <select v-model="form.embedding_provider" class="select">
          <option value="local">Local Hashed Semantic Vectors (384-dim, offline)</option>
          <option value="gemini">Gemini Embeddings (text-embedding-004)</option>
          <option value="openai">OpenAI Embeddings (text-embedding-3-small)</option>
        </select>
      </div>

      <div class="row" style="justify-content: flex-end; margin-top: 6px">
        <button class="btn" @click="emit('close')">Cancel</button>
        <button class="btn btn-primary" @click="save">Save Settings</button>
      </div>
    </div>
  </div>
</template>
