<script setup>
// 输入框 + 发送按钮。回车或点按钮都会提交；提交中禁用，避免重复发送。
const props = defineProps({
  modelValue: { type: String, default: '' },
  disabled: { type: Boolean, default: false },
})

const emit = defineEmits(['update:modelValue', 'send'])

function onInput(e) {
  emit('update:modelValue', e.target.value)
}

function onKeydown(e) {
  // 中文输入法组字时按回车是「确认候选词」，不能当成提交。
  // isComposing 是标准判断；keyCode 229 是部分浏览器在组字时的取值。
  if (e.key !== 'Enter' || e.isComposing || e.keyCode === 229) return
  e.preventDefault()
  submit()
}

function submit() {
  if (props.disabled) return
  emit('send')
}
</script>

<template>
  <div class="input-bar">
    <input
      :value="modelValue"
      :disabled="disabled"
      placeholder="输入你的分析问题，例如：各品类销售额排名前 3 是哪些？"
      @input="onInput"
      @keydown="onKeydown"
    />
    <button :disabled="disabled" @click="submit">
      {{ disabled ? '分析中…' : '发送' }}
    </button>
  </div>
</template>

<style scoped>
.input-bar { display: flex; gap: 8px; padding: 12px 16px; border-top: 1px solid #e5e5e5; }
.input-bar input {
  flex: 1;
  padding: 10px;
  border: 1px solid #d0d0d0;
  border-radius: 6px;
  font-size: 14px;
}
.input-bar button {
  padding: 10px 20px;
  border: none;
  border-radius: 6px;
  background: #2f6fed;
  color: #fff;
  font-size: 14px;
  cursor: pointer;
}
.input-bar button:disabled { background: #a9bdf0; cursor: not-allowed; }
</style>
