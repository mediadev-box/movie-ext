import axios from 'axios'

// 浏览器侧基础路径：fnOS 网关前缀 /app/movie-ext 剥掉后，后端收到 /mp/api/v1/...
// 生产构建用相对路径（base: './'），开发用默认同源（vite proxy 转发）。
export const API_BASE = import.meta.env.VITE_API_BASE || '/app/movie-ext/mp/api/v1/'

const client = axios.create({ baseURL: API_BASE, timeout: 20000 })

client.interceptors.response.use(
  (resp) => resp.data,
  (err) => {
    const status = err?.response?.status
    const detail = err?.response?.data?.detail
    const msg = detail || (status ? `HTTP ${status}` : err.message || '网络异常')
    return Promise.reject(new Error(msg))
  },
)

export const api = {
  get: (url: string, params?: any) => client.get(url, { params }),
  post: (url: string, data?: any) => client.post(url, data ?? {}),
  put: (url: string, data?: any) => client.put(url, data ?? {}),
  delete: (url: string) => client.delete(url),
}

export default api
