// 与后端通信的唯一入口：页面组件不直接写 fetch。
// 后端地址目前写死为本地开发地址（CORS 也只放行 5173 端口）。

const API_BASE = 'http://localhost:8000'

// 单次请求最长等待时间（毫秒）。后端可能要多轮调用模型，所以留得比较宽。
const REQUEST_TIMEOUT_MS = 120000

/**
 * 发送一个问题给后端。
 * @param {string} question 用户问题
 * @param {string|null} threadId 会话 ID；为 null 时由后端新建会话并在响应里返回
 * @returns {Promise<{answer: string, steps: Array, chart: object|null, thread_id: string}>}
 */
export async function postChat(question, threadId) {
  const body = threadId ? { question, thread_id: threadId } : { question }

  // 超时用 AbortController：后端卡死时前端不能一直锁着输入框
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS)

  let resp
  try {
    resp = await fetch(`${API_BASE}/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: controller.signal,
    })
  } catch (e) {
    if (e.name === 'AbortError') {
      throw new Error(`请求超时（超过 ${REQUEST_TIMEOUT_MS / 1000} 秒），后端可能仍在处理，请稍后重试。`)
    }
    // 网络层失败（后端没启动、端口不对等）
    throw new Error('无法连接后端服务，请确认后端已在 http://localhost:8000 启动。')
  } finally {
    clearTimeout(timer)
  }

  if (!resp.ok) {
    throw new Error(await readError(resp))
  }
  return resp.json()
}

/** 把后端的错误响应转成一句可读的中文。 */
async function readError(resp) {
  try {
    const body = await resp.json()
    if (typeof body.detail === 'string') return body.detail
    // 参数校验失败时 detail 是数组，例如 [{msg: '问题不能为空'}]
    if (Array.isArray(body.detail)) {
      return '请求参数不合法：' + body.detail.map((d) => d.msg || JSON.stringify(d)).join('；')
    }
  } catch {
    // 响应不是 JSON，走下面的兜底文案
  }
  return `请求失败（HTTP ${resp.status}）`
}
