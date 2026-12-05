import type { components } from './api-schema'

export type Schema = components['schemas']
let csrfToken = ''

export function setCsrfToken(token: string) {
  csrfToken = token
}

export async function apiFetch(endpoint: string, options: RequestInit = {}) {
  const headers = new Headers(options.headers)
  if (csrfToken && options.method && options.method !== 'GET') headers.set('X-CSRF-Token', csrfToken)
  const response = await fetch('/api/v1' + endpoint, { ...options, headers })
  if (response.status === 401 && !endpoint.startsWith('/auth/')) {
    csrfToken = ''
    window.dispatchEvent(new Event('career-session-ended'))
  }
  return response
}

export class ApiError extends Error {
  constructor(readonly status: number, readonly body: Schema['Error']) {
    super(body.message)
  }
}

export async function read<T>(endpoint: string, signal?: AbortSignal): Promise<T> {
  return request<T>(endpoint, { signal })
}

export async function write<T>(
  endpoint: string, method: 'POST' | 'PATCH', data: unknown, key: string, version?: number,
): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json', 'Idempotency-Key': key }
  if (version !== undefined) headers['X-Expected-Version'] = String(version)
  return request<T>(endpoint, { method, headers, body: JSON.stringify(data) })
}

async function request<T>(endpoint: string, options: RequestInit): Promise<T> {
  const response = await apiFetch(endpoint, options)
  const body = await response.json()
  if (!response.ok) throw new ApiError(response.status, body as Schema['Error'])
  return body as T
}

export function errorMessage(error: unknown) {
  return error instanceof ApiError ? error.message : '无法连接本地服务，请重试'
}
