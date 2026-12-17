<script setup>
import { ref, nextTick } from 'vue'
import Plotly from 'plotly.js-dist'

const messages = ref([])   // 消息列表
const input = ref('')
const threadId = 'demo-' + Math.random().toString(36).slice(2)  // 会话 ID
const loading = ref(false)
const chartRefs = ref({})  // 存放每个图表对应的 DOM 引用

async function send() {
  const q = input.value.trim()
  if (!q || loading.value) return
  input.value = ''
  messages.value.push({ role: 'user', text: q })
  loading.value = true

  const resp = await fetch('http://localhost:8000/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question: q, thread_id: threadId }),
  })
  const data = await resp.json()

  messages.value.push({
    role: 'ai',
    text: data.answer,
    steps: data.steps,
    chart: data.chart,
  })

  // 渲染图表（要等 DOM 更新完成）
  if (data.chart) {
    await nextTick()
    const el = document.getElementById('chart-' + (messages.value.length - 1))
    if (el) Plotly.newPlot(el, JSON.parse(data.chart.chart_json))
  }
  loading.value = false
}
</script>

<template>
  <div class="chat">
    <h1>数据分析 Agent</h1>

    <div class="messages">
      <div v-for="(m, i) in messages" :key="i" :class="['msg', m.role]">
        <!-- 用户消息 -->
        <div v-if="m.role === 'user'" class="bubble">{{ m.text }}</div>

        <!-- AI 消息 -->
        <div v-else class="bubble ai">
          <!-- 执行过程（可折叠） -->
          <details v-if="m.steps && m.steps.length">
            <summary>🔍 执行过程（{{ m.steps.length }} 步）</summary>
            <div v-for="(s, j) in m.steps" :key="j" class="step">
              <span class="tool">{{ s.tool }}</span>
              <pre>{{ JSON.stringify(s.args || s.output, null, 2) }}</pre>
            </div>
          </details>

          <!-- 图表 -->
          <div v-if="m.chart" :id="'chart-' + i" class="chart"></div>

          <!-- 答案文本 -->
          <div class="answer">{{ m.text }}</div>
        </div>
      </div>
    </div>

    <div class="input-bar">
      <input v-model="input" @keyup.enter="send"
             placeholder="输入你的分析问题，例如：各品类销售额排名前3是哪些？" />
      <button @click="send" :disabled="loading">
        {{ loading ? '分析中...' : '发送' }}
      </button>
    </div>
  </div>
</template>

<style scoped>
.chat { max-width: 800px; margin: 0 auto; font-family: sans-serif; }
.messages { height: 70vh; overflow-y: auto; padding: 16px; }
.msg { margin: 12px 0; }
.user .bubble { background: #e8f0fe; padding: 10px; border-radius: 8px; text-align: right; }
.ai .bubble { background: #f5f5f5; padding: 10px; border-radius: 8px; }
.step pre { background: #fff; padding: 8px; border-radius: 4px; font-size: 12px; overflow-x: auto; }
.tool { font-weight: bold; color: #d63384; }
.chart { margin: 10px 0; }
.input-bar { display: flex; gap: 8px; }
.input-bar input { flex: 1; padding: 10px; }
.input-bar button { padding: 10px 20px; }
</style>