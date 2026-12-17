<script setup>
// 消息列表：新消息出现后自动滚到底部。
import { ref, watch, nextTick } from 'vue'
import MessageItem from './MessageItem.vue'

const props = defineProps({
  messages: { type: Array, required: true },
  loading: { type: Boolean, default: false },
})

const listEl = ref(null)

watch(
  () => [props.messages.length, props.loading],
  async () => {
    await nextTick()   // 等 DOM 更新完再滚动
    if (listEl.value) listEl.value.scrollTop = listEl.value.scrollHeight
  }
)
</script>

<template>
  <div ref="listEl" class="messages">
    <p v-if="!messages.length && !loading" class="empty">
      提问开始分析，例如：各品类销售额排名前 3 是哪些？
    </p>

    <MessageItem v-for="m in messages" :key="m.id" :message="m" />

    <div v-if="loading" class="loading">分析中…</div>
  </div>
</template>

<style scoped>
.messages {
  flex: 1;
  overflow-y: auto;
  padding: 16px;
}
.empty { color: #999; text-align: center; margin-top: 40px; }
.loading { color: #888; font-size: 14px; padding: 8px 4px; }
</style>
