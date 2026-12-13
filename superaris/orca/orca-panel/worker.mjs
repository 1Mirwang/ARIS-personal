import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { randomUUID } from 'node:crypto'

async function currentLocalWorkspace(orca) {
  const context = await orca.host.call('workspace.readContext')
  if (!context?.workspaceId) return undefined
  const { workspaces } = await orca.host.call('workspace.list')
  return workspaces.find(row => row.id === context.workspaceId && (row.hostId === 'local' || row.hostId === null))
}

function run(action, payload, progress = () => {}) {
  const settings = JSON.parse(readFileSync(join(process.env.LOCALAPPDATA, 'SuperARIS-Orca', 'install.json'), 'utf8'))
  return new Promise((resolve, reject) => {
    const child = spawn(settings.python, ['-X', 'utf8', '-B', settings.bridge], {
      windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'],
    })
    let timedOut = false
    const timeout = setTimeout(() => { timedOut = true; child.kill() }, 480_000)
    const lines = createInterface({ input: child.stdout, crlfDelay: Infinity })
    let answer
    lines.on('line', line => {
      try {
        const packet = JSON.parse(line)
        if (packet.progress) progress(packet.progress)
        if (packet.result || packet.error) answer = packet
      } catch { /* Ignore startup diagnostics outside the bridge protocol. */ }
    })
    child.stdin.on('error', () => {})
    child.on('error', () => { clearTimeout(timeout); reject(new Error('找不到本机 SuperARIS 启动程序。')) })
    child.on('close', (code, signal) => {
      clearTimeout(timeout)
      if (answer?.result) resolve(answer.result)
      else if (answer?.error) reject(new Error(answer.error))
      else if (timedOut) reject(new Error('等待本地操作超时。请先刷新面板，确认当前角色和会话状态。'))
      else if (code || signal) reject(new Error(`本地程序在返回结果前退出（${code ?? signal}）。请先检查面板中的当前会话。`))
      else reject(new Error('本地程序退出时未返回操作结果。请先刷新面板，确认当前角色和会话状态。'))
    })
    child.stdin.end(JSON.stringify({ action, payload }))
  })
}

export default function activate(orca) {
  const jobs = new Map()
  let running = false
  for (const action of ['catalog', 'codex-models', 'inspect', 'save-api', 'save-role-api', 'save-chat-permission', 'role-prompt',
    'media-target']) {
    orca.panels.handle(action, async payload => await run(action, payload))
  }
  orca.panels.handle('current-project', async () => ({ path: (await currentLocalWorkspace(orca))?.path || '' }))
  orca.panels.handle('media-projects', async payload =>
    await run('media-projects', { preferred: payload?.preferred, current: await currentLocalWorkspace(orca) }))
  orca.panels.handle('submit', ({ action, payload }) => {
    if (!['choose-folder', 'probe', 'start', 'resume', 'switch-chat', 'recover-team', 'apply-role-route', 'restart-role', 'relay-models', 'show-api-key',
      'refresh-efforts', 'resume-receiver', 'standalone-test', 'standalone-launch', 'media-launch'].includes(action)) {
      throw new Error('不支持此操作。')
    }
    if (running) throw new Error('已有一项操作在进行。')
    const id = randomUUID()
    const job = { state: 'running', progress: '' }
    jobs.set(id, job)
    if (jobs.size > 30) jobs.delete(jobs.keys().next().value)
    running = true
    Promise.resolve().then(() => run(action, payload, message => { job.progress = message }))
      .then(result => Object.assign(job, { state: 'done', result }),
        error => Object.assign(job, { state: 'failed', error: error.message }))
      .finally(() => { running = false })
    return { id }
  })
  orca.panels.handle('job', ({ id }) => jobs.get(id) || { state: 'failed', error: '操作状态不可用，请先检查 Orca 中的团队。' })
  orca.commands.register('superaris.open', async () => (await run('open-panel', {})).message)
}
