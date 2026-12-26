<script setup>
import { computed } from 'vue'

const props = defineProps({
  text: { type: String, default: '' },
})
const emit = defineEmits(['open-citation'])

const CITE_RE = /^([A-Za-z0-9_./-]+\.(?:py|js|jsx|ts|tsx|mjs)):(\d+)(?:-(\d+))?$/

function tokenizeInline(line) {
  const parts = []
  const re = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g
  let last = 0
  let m
  while ((m = re.exec(line)) !== null) {
    if (m.index > last) parts.push({ type: 'text', value: line.slice(last, m.index) })
    const tok = m[0]
    if (tok.startsWith('**')) {
      parts.push({ type: 'bold', value: tok.slice(2, -2) })
    } else if (tok.startsWith('`')) {
      const inner = tok.slice(1, -1)
      const cm = CITE_RE.exec(inner)
      if (cm) {
        parts.push({
          type: 'cite',
          value: inner,
          file: cm[1],
          startLine: Number(cm[2]),
          endLine: cm[3] ? Number(cm[3]) : Number(cm[2]) + 15,
        })
      } else {
        parts.push({ type: 'code', value: inner })
      }
    } else {
      parts.push({ type: 'italic', value: tok.slice(1, -1) })
    }
    last = re.lastIndex
  }
  if (last < line.length) parts.push({ type: 'text', value: line.slice(last) })
  return parts
}

const blocks = computed(() => {
  const rawLines = (props.text || '').split('\n')
  const out = []
  let listBuf = []

  const flushList = () => {
    if (listBuf.length) {
      out.push({ type: 'ul', items: listBuf })
      listBuf = []
    }
  }

  for (const line of rawLines) {
    const trimmed = line.trim()
    if (!trimmed) {
      flushList()
      continue
    }
    if (trimmed.startsWith('#### ')) {
      flushList()
      out.push({ type: 'h4', tokens: tokenizeInline(trimmed.slice(5)) })
    } else if (trimmed.startsWith('### ')) {
      flushList()
      out.push({ type: 'h3', tokens: tokenizeInline(trimmed.slice(4)) })
    } else if (trimmed.startsWith('> ')) {
      flushList()
      out.push({ type: 'quote', tokens: tokenizeInline(trimmed.slice(2)) })
    } else if (trimmed.startsWith('- ') || trimmed.startsWith('* ')) {
      listBuf.push(tokenizeInline(trimmed.slice(2)))
    } else {
      flushList()
      out.push({ type: 'p', tokens: tokenizeInline(trimmed) })
    }
  }
  flushList()
  return out
})
</script>

<template>
  <div class="md-body">
    <template v-for="(blk, i) in blocks" :key="i">
      <h3 v-if="blk.type === 'h3'">
        <template v-for="(t, j) in blk.tokens" :key="j">
          <strong v-if="t.type === 'bold'">{{ t.value }}</strong>
          <em v-else-if="t.type === 'italic'">{{ t.value }}</em>
          <button v-else-if="t.type === 'cite'" class="cite-pill" @click="emit('open-citation', t)">{{ t.value }}</button>
          <code v-else-if="t.type === 'code'" class="inline-code">{{ t.value }}</code>
          <span v-else>{{ t.value }}</span>
        </template>
      </h3>
      <h4 v-else-if="blk.type === 'h4'">
        <template v-for="(t, j) in blk.tokens" :key="j">
          <strong v-if="t.type === 'bold'">{{ t.value }}</strong>
          <button v-else-if="t.type === 'cite'" class="cite-pill" @click="emit('open-citation', t)">{{ t.value }}</button>
          <code v-else-if="t.type === 'code'" class="inline-code">{{ t.value }}</code>
          <span v-else>{{ t.value }}</span>
        </template>
      </h4>
      <blockquote v-else-if="blk.type === 'quote'">
        <template v-for="(t, j) in blk.tokens" :key="j">
          <strong v-if="t.type === 'bold'">{{ t.value }}</strong>
          <button v-else-if="t.type === 'cite'" class="cite-pill" @click="emit('open-citation', t)">{{ t.value }}</button>
          <code v-else-if="t.type === 'code'" class="inline-code">{{ t.value }}</code>
          <span v-else>{{ t.value }}</span>
        </template>
      </blockquote>
      <ul v-else-if="blk.type === 'ul'">
        <li v-for="(item, k) in blk.items" :key="k">
          <template v-for="(t, j) in item" :key="j">
            <strong v-if="t.type === 'bold'">{{ t.value }}</strong>
            <em v-else-if="t.type === 'italic'">{{ t.value }}</em>
            <button v-else-if="t.type === 'cite'" class="cite-pill" @click="emit('open-citation', t)">{{ t.value }}</button>
            <code v-else-if="t.type === 'code'" class="inline-code">{{ t.value }}</code>
            <span v-else>{{ t.value }}</span>
          </template>
        </li>
      </ul>
      <p v-else>
        <template v-for="(t, j) in blk.tokens" :key="j">
          <strong v-if="t.type === 'bold'">{{ t.value }}</strong>
          <em v-else-if="t.type === 'italic'">{{ t.value }}</em>
          <button v-else-if="t.type === 'cite'" class="cite-pill" @click="emit('open-citation', t)">{{ t.value }}</button>
          <code v-else-if="t.type === 'code'" class="inline-code">{{ t.value }}</code>
          <span v-else>{{ t.value }}</span>
        </template>
      </p>
    </template>
  </div>
</template>
