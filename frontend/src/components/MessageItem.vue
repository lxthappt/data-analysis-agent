<script setup>
// 单条消息：用户的气泡，或者 Agent 的回答（执行过程 + 图表 + 结论）。
import ChartView from './ChartView.vue'

defineProps({
  message: { type: Object, required: true },
})

function formatJson(value) {
  return JSON.stringify(value, null, 2)
}
</script>

<template>
  <div :class="['msg', message.role]">
    <div v-if="message.role === 'user'" class="bubble">
      {{ message.text }}
    </div>

    <div v-else class="bubble ai">
      <!-- 执行过程（可折叠） -->
      <details v-if="message.steps && message.steps.length" class="steps">
        <summary>执行过程（{{ message.steps.length }} 步）</summary>
        <div v-for="(s, i) in message.steps" :key="i" class="step">
          <div class="step-head">
            <span class="tool">{{ s.tool }}</span>
            <span class="kind">{{ s.type === 'tool_call' ? '调用' : '返回' }}</span>
          </div>
          <pre>{{ formatJson(s.type === 'tool_call' ? s.args : s.output) }}</pre>
        </div>
      </details>

      <!-- 图表 -->
      <ChartView v-if="message.chart" :chart="message.chart" />

      <!-- 结论 -->
      <div class="answer">{{ message.text }}</div>
    </div>
  </div>
</template>

<style scoped>
.msg { margin: 14px 0; display: flex; }
.msg.user { justify-content: flex-end; }
.bubble {
  max-width: 85%;
  padding: 10px 14px;
  border-radius: 10px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}
.user .bubble { background: #e8f0fe; }
.ai .bubble { background: #f5f6f8; width: 100%; }
.steps { margin-bottom: 10px; }
.steps summary { cursor: pointer; color: #555; font-size: 14px; }
.step { margin-top: 8px; }
.step-head { display: flex; gap: 8px; align-items: baseline; }
.tool { font-weight: 600; color: #d63384; font-size: 13px; }
.kind { font-size: 12px; color: #888; }
.step pre {
  margin: 4px 0 0;
  padding: 8px;
  background: #fff;
  border-radius: 4px;
  font-size: 12px;
  overflow-x: auto;
}
.answer { white-space: pre-wrap; }
</style>
