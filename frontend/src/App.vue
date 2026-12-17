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
const threadId = ref(null)        // null 表示还没有会话，由后端新建并返回
const retryTarget = ref(null)     // 发送失败的那条消息，点「重试」时复用

const MAX_QUESTION_LENGTH = 2000  // 与后端 ChatRequest 的限制保持一致

let nextId = 1

async function send() {
  const question = input.value.trim()
  if (!question || loading.value) return   // 空问题不提交；请求执行中不重复提交
  if (question.length > MAX_QUESTION_LENGTH) {
    error.value = `问题过长（${question.length} 字），最多 ${MAX_QUESTION_LENGTH} 字，请精简后再试。`
    return   // 不清空输入框，用户可以直接删减
  }

  input.value = ''
  await ask(question, null)
}

/**
 * 发送一次提问。
 * failedMsg：重试时传入之前失败的那条消息，复用它而不是再插一条重复的用户气泡。
 */
async function ask(question, failedMsg) {
  let msg
  if (failedMsg) {
    msg = failedMsg
  } else {
    messages.value.push({ id: nextId++, role: 'user', text: question, failed: false })
    // 取数组里的响应式代理来修改，直接改原始对象不会触发重新渲染
    msg = messages.value[messages.value.length - 1]
  }

  msg.failed = false
  error.value = ''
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
    retryTarget.value = null
  } catch (e) {
    // 失败时保留用户的问题并标记为失败，用户可以点「重试」，输入不会丢失
    msg.failed = true
    retryTarget.value = msg
    error.value = e.message || '请求失败，请稍后重试。'
  } finally {
    loading.value = false
  }
}

function retry() {
  if (!retryTarget.value || loading.value) return
  ask(retryTarget.value.text, retryTarget.value)
}

function newSession() {
  if (loading.value) return
  messages.value = []
  threadId.value = null   // 清空会话 ID，下一次提问会得到全新上下文
  retryTarget.value = null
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

    <p v-if="error" class="error">
      {{ error }}
      <button v-if="retryTarget" class="retry" :disabled="loading" @click="retry">重试</button>
    </p>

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
.retry {
  margin-left: 8px;
  padding: 2px 10px;
  border: 1px solid #d99aa0;
  border-radius: 4px;
  background: #fff;
  color: #b02a37;
  cursor: pointer;
}
.retry:disabled { color: #ccc; border-color: #ddd; cursor: not-allowed; }
</style>
