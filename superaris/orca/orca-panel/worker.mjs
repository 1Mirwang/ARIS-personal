import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { randomUUID } from 'node:crypto'

function run(action, payload, progress = () => {}) {
  const settings = JSON.parse(readFileSync(join(process.env.LOCALAPPDATA, 'SuperARIS-Orca', 'install.json'), 'utf8'))
  return new Promise((resolve, reject) => {
    const child = spawn(settings.python, ['-X', 'utf8', '-B', settings.bridge], {
      windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'],
    })
    const timeout = setTimeout(() => child.kill(), 480_000)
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
    child.on('close', () => {
      clearTimeout(timeout)
      if (answer?.result) resolve(answer.result)
      else reject(new Error(answer?.error || '本地操作未完成。请检查 Orca 或稍后重试。'))
    })
    child.stdin.end(JSON.stringify({ action, payload }))
  })
}

export default function activate(orca) {
  const jobs = new Map()
  let running = false
  for (const action of ['catalog', 'inspect', 'save-api', 'save-role-api', 'save-chat-permission', 'role-prompt']) {
    orca.panels.handle(action, async payload => await run(action, payload))
  }
  orca.panels.handle('submit', ({ action, payload }) => {
    if (!['choose-folder', 'probe', 'start', 'resume', 'switch-chat', 'apply-role-route', 'relay-models', 'show-api-key'].includes(action)) {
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
