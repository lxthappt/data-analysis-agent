<script setup>
// 渲染后端返回的一张 Plotly 图表。
// 后端给的是 { chart_json: "<Figure JSON 字符串>" }，这里负责解析和绘制。
import { ref, onMounted, onBeforeUnmount } from 'vue'
import Plotly from 'plotly.js-dist'

const props = defineProps({
  chart: { type: Object, required: true },
})

const el = ref(null)
const error = ref('')

onMounted(() => {
  if (!el.value) return
  try {
    const fig = JSON.parse(props.chart.chart_json)
    Plotly.newPlot(el.value, fig.data || [], fig.layout || {}, { responsive: true })
  } catch (e) {
    error.value = '图表数据解析失败，无法渲染：' + e.message
  }
})

onBeforeUnmount(() => {
  // 组件销毁时释放图表，避免内存泄漏
  if (el.value) Plotly.purge(el.value)
})
</script>

<template>
  <div class="chart-wrap">
    <div v-if="error" class="chart-error">{{ error }}</div>
    <div v-else ref="el" class="chart"></div>
  </div>
</template>

<style scoped>
.chart { min-height: 320px; }
.chart-error {
  padding: 10px;
  border-radius: 6px;
  background: #fff3f3;
  color: #b02a37;
  font-size: 13px;
}
</style>
