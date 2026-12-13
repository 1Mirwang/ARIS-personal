import { createHash } from 'node:crypto'
import { spawnSync } from 'node:child_process'
import { readFileSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

const marker = /(^|\s)(['"]?)(--model|-m)\2(\s+|=)(['"]?)(superaris-route-[a-f0-9]{32})\5(?=\s|$)/
const modelId = /^[a-z0-9][a-z0-9._:/-]{0,127}$/i
const safeEndpoint = /^(?:https:\/\/[a-z0-9.-]+|http:\/\/(?:127\.0\.0\.1|localhost))(?::[0-9]{1,5})?(?:\/[a-z0-9._~/-]*)?$/i
const relay = 'https://sub2api.myapizz.xyz/v1'

function apiKey(route) {
  if (route.source === 'local') {
    if (!/^(?:local-[a-f0-9]{32}|role-(?:main|engineer|writer)(?:-(?:aiping|relay)-(?:claude|codex))?|(?:aiping|relay)-(?:claude|codex))$/.test(route.card)) {
      throw new Error('Invalid local API card.')
    }
    const data = join(process.env.LOCALAPPDATA, 'SuperARIS-Orca')
    const raw = readFileSync(join(data, 'api-profiles', `${route.card}.json`))
    if (createHash('sha256').update(raw).digest('hex') !== route.digest) {
      throw new Error('The local API card changed. Refresh it and launch again.')
    }
    const config = JSON.parse(raw)
    if (config.agent !== route.agent || config.endpoint !== route.endpoint || config.auth_field !== route.authField) {
      throw new Error('The local API card does not match this role.')
    }
    const owner = route.role === 'standalone' ? route.credentialRole : route.role
    if ((config.role && config.role !== owner) || (config.effort || '') !== (route.effort || '') ||
        (config.context_window ?? null) !== (route.contextWindow ?? null)) {
      throw new Error('The saved API parameters do not match this launch.')
    }
    const install = JSON.parse(readFileSync(join(data, 'install.json'), 'utf8'))
    const child = spawnSync(install.vaultPython || install.python, ['-X', 'utf8', '-B', '-S', install.vault], {
      input: JSON.stringify({ ciphertext: config.ciphertext }), encoding: 'utf8', windowsHide: true,
      timeout: 1800, maxBuffer: 8192,
    })
    if (child.error?.code === 'ETIMEDOUT') throw new Error('Timed out unlocking the local API Key.')
    if (child.status !== 0 || !child.stdout?.trim()) throw new Error('Windows could not unlock the API Key.')
    return child.stdout.trim()
  }
  const { DatabaseSync } = process.getBuiltinModule('node:sqlite')
  const database = new DatabaseSync(join(homedir(), '.cc-switch', 'cc-switch.db'), { readOnly: true })
  try {
    const row = database.prepare('SELECT settings_config FROM providers WHERE app_type = ? AND id = ?')
      .get(route.agent, route.card)
    if (!row || createHash('sha256').update(row.settings_config).digest('hex') !== route.digest) {
      throw new Error('Provider changed; check the card and prepare the launch again.')
    }
    const settings = JSON.parse(row.settings_config)
    const key = route.agent === 'codex' ? settings.auth?.OPENAI_API_KEY : settings.env?.[route.authField]
    if (typeof key !== 'string' || !key.trim() || key.startsWith('REPLACE_WITH_')) {
      throw new Error('The selected CC Switch card is missing its API key.')
    }
    return key.trim()
  } finally {
    database.close()
  }
}

export default function activate(orca) {
  orca.hooks.on('agent.launch.before', (event, next) => {
    const match = marker.exec(event.command)
    if (!match) {
      if (/superaris-route-[a-f0-9]{32}/.test(event.command)) return { deny: 'SuperARIS: unrecognized model flag format.' }
      return
    }
    const [text, space, flagQuote, flag, separator, quote, ticket] = match
    try {
      const root = join(process.env.LOCALAPPDATA, 'SuperARIS-Orca', 'launches')
      const route = JSON.parse(readFileSync(join(root, `${ticket}.json`), 'utf8'))
      if (route.expires <= Date.now() / 1000 || route.workspace !== event.workspaceId ||
          (route.agent === 'agy' ? 'antigravity' : route.agent) !== event.agent || !modelId.test(route.model)) {
        throw new Error('Launch assignment expired or did not match the workspace, client and model.')
      }
      const env = { ...event.env }
      const args = []
      if (route.card && (!safeEndpoint.test(route.endpoint) || !/^[a-f0-9]{64}$/.test(route.digest))) {
        throw new Error('Unsupported API endpoint or card fingerprint.')
      }
      if (route.agent === 'codex') {
        if (route.card) {
          env.SUPERARIS_ROLE_API_KEY = apiKey(route)
          const provider = `superaris_${route.digest.slice(0, 12)}`
          args.push('-c', `model_provider=${provider}`)
          for (const [key, value] of Object.entries({name: route.endpoint === relay ? 'OpenAI' : 'SuperARIS', base_url: route.endpoint,
            env_key: 'SUPERARIS_ROLE_API_KEY', wire_api: 'responses', requires_openai_auth: false,
            supports_websockets: false})) {
            args.push('-c', `model_providers.${provider}.${key}=${value}`)
          }
          if (route.endpoint === relay) {
            for (const setting of [
              'review_model=gpt-6.1-sol', 'web_search=live', 'sandbox_workspace_write.network_access=true',
              `model_providers.${provider}.http_headers.x-openai-actor-authorization=local-image-extension`,
              'features.image_generation=true', 'features.goals=true',
            ]) args.push('-c', setting)
          }
        } else {
          args.push('-c', 'model_provider=openai', '-c', 'forced_login_method=chatgpt')
        }
        if (route.effort) {
          if (!/^(none|minimal|low|medium|high|xhigh|max)$/.test(route.effort)) throw new Error('Invalid reasoning effort.')
          args.push('-c', `model_reasoning_effort=${route.effort}`)
        }
        if (route.contextWindow != null) {
          if (!Number.isInteger(route.contextWindow) || route.contextWindow < 1024 || route.contextWindow > 10000000) {
            throw new Error('Invalid context window.')
          }
          args.push('-c', `model_context_window=${route.contextWindow}`)
        }
      } else if (route.agent === 'claude' && route.card) {
        if (route.effort) {
          if (!/^(low|medium|high|xhigh|max)$/.test(route.effort)) throw new Error('Invalid Claude effort.')
          args.push('--effort', route.effort)
        }
        if (!['ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN'].includes(route.authField)) throw new Error('Unsupported Claude authentication field.')
        env.ANTHROPIC_BASE_URL = route.endpoint === relay ? relay.slice(0, -3) : route.endpoint
        env.ANTHROPIC_API_KEY = route.authField === 'ANTHROPIC_API_KEY' ? apiKey(route) : ''
        env.ANTHROPIC_AUTH_TOKEN = route.authField === 'ANTHROPIC_AUTH_TOKEN' ? apiKey(route) : ''
        env.ANTHROPIC_MODEL = route.model
        for (const alias of ['SONNET', 'OPUS', 'HAIKU']) env[`ANTHROPIC_DEFAULT_${alias}_MODEL`] = route.model
        env.CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC = '1'
        if (route.role === 'standalone') {
          if (!/^claude-[a-f0-9]{20}\.json$/.test(route.claudeSettings)) throw new Error('Invalid standalone settings file.')
          const settings = join(process.env.LOCALAPPDATA, 'SuperARIS-Orca', 'standalone', route.claudeSettings)
          args.push('--settings', "'" + settings.replaceAll("'", "''") + "'")
        }
      } else if (route.agent !== 'agy' || route.card !== null || route.source !== 'official') {
        throw new Error('Unsupported client and provider combination.')
      }
      const modelArg = `${flagQuote}${flag}${flagQuote}${separator}${quote}${route.model}${quote}`
      const replacement = `${space}${[...args, modelArg].join(' ')}`
      const command = event.command.slice(0, match.index) + replacement + event.command.slice(match.index + text.length)
      writeFileSync(join(root, `${ticket}.ack.json`), JSON.stringify({ workspace: route.workspace,
        role: route.role, agent: route.agent, provider: route.provider, model: route.model }), { flag: 'wx' })
      return next({ ...event, command, env })
    } catch (error) {
      const hint = typeof error?.message === 'string' && !error.code ? error.message : 'Could not read the local routing assignment.'
      return { deny: `SuperARIS: ${hint}` }
    }
  })
}
