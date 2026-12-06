import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import type { ExtensionAPI } from '@earendil-works/pi-coding-agent'

const readOnly = new Set(['read', 'grep', 'find', 'ls'])
const managedProvider = /^superaris-(main|engineer|writer)-[a-f0-9]{16}$/

export default function (pi: ExtensionAPI) {
  const owners = new Map<string, string>()
  function remember(session: string, provider?: string) {
    const role = provider?.match(managedProvider)?.[1]
    if (role && !owners.has(session)) owners.set(session, role)
    return owners.get(session)
  }

  pi.on('session_start', (_event, ctx) => {
    remember(ctx.sessionManager.getSessionId(), ctx.model?.provider)
  })
  pi.on('model_select', (event, ctx) => {
    remember(ctx.sessionManager.getSessionId(), event.model.provider)
  })
  pi.on('tool_call', async (event, ctx) => {
    const role = remember(ctx.sessionManager.getSessionId(), ctx.model?.provider)
    if (!role || readOnly.has(event.toolName)) return

    let mode = 'ask'
    try {
      const file = join(process.env.LOCALAPPDATA || '', 'SuperARIS-Orca', 'chat-permissions.json')
      const configured = JSON.parse(readFileSync(file, 'utf8'))[role]
      if (configured === 'inherit' || configured === 'readonly') mode = configured
    } catch { /* Require confirmation if the policy is unavailable. */ }

    if (mode === 'inherit') return
    if (mode === 'readonly') return { block: true, reason: '此 SuperARIS 角色配置为只读。' }
    const input = event.input as Record<string, unknown>
    const target = input.command ?? input.path ?? input.file_path
    const detail = typeof target === 'string' ? `${event.toolName}\n${target.slice(0, 600)}` : event.toolName
    if (!ctx.hasUI || !(await ctx.ui.confirm('SuperARIS · 确认执行工具', detail))) {
      return { block: true, reason: '这次 SuperARIS 工具调用尚未获得批准。' }
    }
  })
}
