// Address exactly one chat on the same local runtime the launcher verified.
const path = require('node:path')
const { stdin } = require('node:process')

async function main() {
  const chunks = []
  for await (const chunk of stdin) chunks.push(chunk)
  const { cli, runtimeId, sessionId, action } = JSON.parse(Buffer.concat(chunks).toString('utf8'))
  const methods = { focus: 'agentSession.reveal', stop: 'agentSession.close', levels: 'agentSession.options' }
  if (!Object.hasOwn(methods, action) || !/^[a-f0-9-]{36}$/i.test(sessionId)) {
    throw new Error('无效的角色会话操作。')
  }
  const { RuntimeClient } = require(path.join(cli, 'runtime', 'client.js'))
  const { getDefaultUserDataPath } = require(path.join(cli, 'runtime', 'profile', 'metadata.js'))
  const client = new RuntimeClient(getDefaultUserDataPath(), 20000, null, null)
  const status = await client.call('status.get')
  if (status._meta?.runtimeId !== runtimeId) throw new Error('Orca 运行实例已变化。')
  const result = await client.call(methods[action], { sessionId })
  if (!result.ok || (action === 'stop' && result.result?.ok !== true)) {
    throw new Error('Orca 未确认该角色的会话操作。')
  }
  if (action === 'levels') {
    const { current, models } = result.result
    const row = models.find(item => item.id === current.model)
    console.log(JSON.stringify({ model: current.model, levels: row?.efforts?.map(e => e.value) ?? null }))
  } else console.log(JSON.stringify({ ok: true }))
}

main().catch(() => {
  console.log(JSON.stringify({ ok: false }))
  process.exitCode = 1
})
