<script setup>
// 页面骨架与对话状态：消息列表、当前会话 ID、加载与错误状态。
// 具体展示交给子组件，网络请求交给 api/chat.js。
import { ref } from 'vue'
import { postChat } from './api/chat.js'
import MessageList from './components/MessageList.vue'
import ChatInput from './components/ChatInput.vue'

const messages = ref([])
const input = ref('')
const loading = ref(false)
const error = ref('')
const threadId = ref(null)   // null 表示还没有会话，由后端新建并返回

let nextId = 1

async function send() {
  const question = input.value.trim()
  if (!question || loading.value) return   // 空问题不提交；请求执行中不重复提交

  input.value = ''
  error.value = ''
  messages.value.push({ id: nextId++, role: 'user', text: question })
  loading.value = true

  try {
    const data = await postChat(question, threadId.value)
    threadId.value = data.thread_id   // 后续追问沿用同一个会话
    messages.value.push({
      id: nextId++,
      role: 'ai',
      text: data.answer,
      steps: data.steps || [],
      chart: data.chart || null,
    })
  } catch (e) {
    error.value = e.message || '请求失败，请稍后重试。'
  } finally {
    loading.value = false
  }
}

function newSession() {
  if (loading.value) return
  messages.value = []
  threadId.value = null   // 清空会话 ID，下一次提问会得到全新上下文
  error.value = ''
}
</script>

<template>
  <div class="chat">
    <header class="head">
      <h1>数据分析 Agent</h1>
      <button class="new" :disabled="loading || !messages.length" @click="newSession">
        新会话
      </button>
    </header>

    <MessageList :messages="messages" :loading="loading" />

    <p v-if="error" class="error">{{ error }}</p>

    <ChatInput v-model="input" :disabled="loading" @send="send" />
  </div>
</template>

<style scoped>
.chat {
  max-width: 860px;
  height: 100vh;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
}
.head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  border-bottom: 1px solid #e5e5e5;
}
.head h1 { font-size: 18px; margin: 0; }
.new {
  padding: 6px 12px;
  border: 1px solid #d0d0d0;
  border-radius: 6px;
  background: #fff;
  cursor: pointer;
}
.new:disabled { color: #bbb; cursor: not-allowed; }
.error {
  margin: 0 16px 8px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #fff3f3;
  color: #b02a37;
  font-size: 14px;
}
</style>
