// Apply the supported agent Command setting in a dedicated Orca profile.
const path = require('node:path')
const fs = require('node:fs')
const { stdin } = require('node:process')

// Isolated profiles have no saved model catalog on first launch. Populate the
// correct workspace's picker, and check it via the same API as the composer.
async function verifyMenu(client, { sessionId, agent, model, levels }) {
  const options = async () => {
    const menu = await client.call('agentSession.options', { sessionId })
    const row = menu.result?.models?.find(m => m.id === model)
    return row?.efforts?.map(e => e.value) || []
  }
  const matches = list => levels.length === list.length && levels.every(v => list.includes(v))
  let actual = await options()
  if (!matches(actual)) {
    await client.call('agentSession.modelCatalog', { agent, sessionId, relist: true, waitForListing: true })
    actual = await options()
  }
  return { ok: matches(actual), levels: actual }
}

async function main() {
  const chunks = []
  for await (const chunk of stdin) chunks.push(chunk)
  const input = JSON.parse(Buffer.concat(chunks).toString('utf8'))
  const parent = fs.realpathSync(path.join(process.env.LOCALAPPDATA, 'SuperARIS-Orca', 'native-relays'))
  const profile = fs.realpathSync(input.profile)
  if (!/^[a-f0-9]{24}$/.test(path.basename(profile)) || path.dirname(profile).toLowerCase() !== parent.toLowerCase()) {
    throw new Error('Only a dedicated SuperARIS relay profile may be configured.')
  }
  const { RuntimeClient } = require(path.join(input.cli, 'runtime', 'client.js'))
  const client = new RuntimeClient(profile, 35000, null, null)
  if (input.sessionId) {
    console.log(JSON.stringify(await verifyMenu(client, input)))
    return
  }
  const current = await client.call('settings.getAgentLaunch')
  if (current.result.settings.agentCmdOverrides?.[input.agent] !== input.command) {
    await client.call('settings.mutateAgentLaunch', { type: 'command', agent: input.agent, value: input.command })
  }
  console.log(JSON.stringify({ ok: true }))
}

module.exports = { verifyMenu }
if (require.main === module) main().catch(error => {
  console.log(JSON.stringify({ error: error.message || 'Orca could not set its isolated launch command.' }))
  process.exitCode = 1
})
