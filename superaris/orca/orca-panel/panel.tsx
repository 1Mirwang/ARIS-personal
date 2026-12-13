import { atom, read, set, on, plugin, Badge, Box, Callout, Collapsible, IconButton, Text, Stack, Row,
  Input, Textarea, Select, Button, Separator, Spinner, Tabs, Tab } from 'orca'
import { loadMedia, mediaPanel, openMedia } from './media'
import { Actions, FieldPair, PanelSection } from './layout'

const names = { main: '主控', engineer: '工程', writer: '研究与写作' }
const project = atom('')
const inspected = atom(null)
const profiles = atom([])
const roles = atom({})
const defaults = atom({})
const surface = atom('chat')
const chatPermissions = atom({})
const note = atom({ text: '', error: false })
const busy = atom(false)
const editing = atom('')
const view = atom('team')
const expandedRole = atom('')
const restartConfirm = atom(null)
const advancedRole = atom('')
const showUnconfigured = atom(false)
const manualModel = atom('')
const codexModels = atom([])
const effortModels = atom({})
let modelRequest = 0
const probeResults = atom({})
const savedChanges = atom({})
const packet = atom(null)
const standaloneOptions = atom([])
const solo = atom({ directory: null, harness: 'codex', channel: 'official', profile: '', model: null, surface: '' })
const soloTested = atom('')
const returnView = atom('')
const blank = { preset: '', agent: 'codex', endpoint: '', model: '', key: '', auth: 'ANTHROPIC_AUTH_TOKEN',
  base: '', effort: '', contextWindow: '' }
const form = atom(blank)
const discovered = atom([])

function tell(text, error = false) { set(note, { text, error }) }

async function perform(work, label) {
  if (read(busy)) return
  set(busy, true)
  tell(label)
  try { await work() } catch (error) { tell(error?.message || '操作失败。', true) }
  finally { set(busy, false) }
}

function applyProject(info, reset = false) {
  if (!info) return
  if (reset || read(inspected)?.path !== info.path) {
    const selected = { ...read(defaults) }
    for (const [role, binding] of Object.entries(info.roles || {})) {
      const card = activeCard(binding, role)
      if (card) selected[role] = { profile: card.id, model: binding.model }
    }
    set(roles, selected)
    resetRoleControls()
  }
  set(project, info.path)
  set(inspected, info)
}

function activeCard(binding, role) {
  if (!binding) return undefined
  const eligible = read(profiles).filter(card => !card.role || card.role === role)
  return eligible.find(card => card.id === binding.profileId) ||
    eligible.find(card => card.label === binding.provider && (!binding.agent || card.agent === binding.agent)
      && (!binding.endpoint || card.endpoint === binding.endpoint))
}

function resetRoleControls() {
  set(expandedRole, '')
  set(restartConfirm, null)
  set(advancedRole, '')
  set(showUnconfigured, false)
  set(manualModel, '')
  set(editing, '')
  set(form, blank)
  set(packet, null)
  set(probeResults, {})
  set(savedChanges, {})
}

function changeProject(value) {
  set(project, value)
  if (read(inspected)) {
    set(inspected, null)
    set(roles, { ...read(defaults) })
    resetRoleControls()
    tell('')
  }
}

function openRole(role) {
  const closing = read(expandedRole) === role
  set(expandedRole, closing ? '' : role)
  set(advancedRole, '')
  set(manualModel, '')
  set(showUnconfigured, false)
  if (read(editing) && read(editing) !== 'shared') openEditor(read(editing))
}

function effortChoices(agent, model) {
  const raw = (model || '').trim().toLowerCase().replace(/^models\//, '')
  const key = raw === 'carbon4' ? 'gemini-4-carbon' : raw === 'opus-5.5' ? 'claude-opus-5-5' : raw
  const choices = read(effortModels)[key] || []
  if (agent === 'claude') return choices.filter(v => !['off', 'minimal'].includes(v))
  if (agent === 'gemini' && !/^gem(ini-|ma-)/.test(key)) return []
  return choices.filter(v => agent !== 'gemini' || v !== 'max').map(v => v === 'off' ? 'none' : v)
}

function formField(key, value) {
  const next = { ...read(form), [key]: value }
  if (key === 'model' && !effortChoices(next.agent, value).includes(next.effort)) next.effort = ''
  set(form, next)
}

function loadForm(card, model = card?.models[0] || '') {
  set(discovered, [])
  set(form, card ? { ...blank, base: card.id, preset: card.preset || '', agent: card.agent,
    endpoint: card.endpoint || '', model, auth: card.auth || blank.auth,
    effort: effortChoices(card.agent, model).includes(card.effort) ? card.effort : '',
    contextWindow: String(card.contextWindow ?? '') } : blank)
}

function openEditor(target, preferred) {
  if (read(editing) === target && (!preferred || read(form).base === preferred.id)) {
    set(form, blank)
    set(editing, '')
    if (read(returnView)) {
      set(view, read(returnView))
      set(returnView, '')
    }
    return
  }
  const current = read(roles)[target]
  const cards = read(profiles)
  const source = preferred || cards.find(card => card.id === current?.profile) ||
    cards.find(card => target === 'shared' && card.preset && !card.role)
  loadForm(source, current?.model || source?.models[0] || '')
  set(editing, target)
  tell('')
}

async function job(action, payload) {
  const { id } = await plugin.request('submit', { action, payload })
  while (true) {
    const status = await plugin.request('job', { id })
    if (status.state === 'done') return status.result
    if (status.state === 'failed') throw new Error(status.error)
    if (status.progress) tell(status.progress)
    await new Promise(resolve => setTimeout(resolve, 900))
  }
}

function checkProject() {
  return perform(async () => {
    const reply = await plugin.request('inspect', { project: read(project) })
    applyProject(reply.project)
    tell(reply.project.bound ? '该目录已有团队。' : reply.project.exists ? '目录可用于启动新团队。' : '启动时会创建这个文件夹。')
  }, '正在检查目录…')
}

function useCurrentProject() {
  return perform(async () => {
    const { path } = await plugin.request('current-project')
    if (!path) throw new Error('请先在 Orca 打开一个本机工作区。')
    const reply = await plugin.request('inspect', { project: path })
    applyProject(reply.project)
    tell('')
  }, '正在读取 Orca 当前项目…')
}

function chooseFolder() {
  return perform(async () => {
    const reply = await job('choose-folder', {})
    applyProject(reply.project)
    tell(reply.project ? (reply.project.bound ? '已选择已有团队的目录。' : '已选择研究项目文件夹。') : '')
  }, '请选择研究项目文件夹…')
}

function saveApi() {
  return perform(async () => {
    const role = read(editing)
    const shared = role === 'shared'
    const reply = await plugin.request(shared ? 'save-api' : 'save-role-api', { ...read(form), role })
    if (shared) {
      const oldCard = read(profiles).find(card => card.id === reply.profile)
      const newCard = reply.profiles.find(card => card.id === reply.profile)
      set(roles, Object.fromEntries(Object.entries(read(roles)).map(([name, row]) => [
        name, row.profile === reply.profile && (!row.model || row.model === oldCard?.models[0])
          ? { ...row, model: newCard.models[0] || '' } : row,
      ])))
    } else set(roles, { ...read(roles), [role]: reply.roles[role] })
    set(profiles, reply.profiles)
    set(defaults, reply.roles)
    if (reply.standalone) set(standaloneOptions, reply.standalone)
    loadMedia(reply.media)
    const affected = shared ? Object.keys(names).filter(name => read(roles)[name]?.profile === reply.profile) : [role]
    const pending = { ...read(savedChanges) }
    const tests = { ...read(probeResults) }
    for (const name of affected) {
      pending[name] = reply.profile
      delete tests[name]
    }
    set(savedChanges, pending)
    set(probeResults, tests)
    set(form, blank)
    set(editing, '')
    if (shared && read(returnView)) {
      if (read(returnView) === 'solo') {
        set(solo, { ...read(solo), profile: reply.profile, model: newProfileModel(reply.profiles, reply.profile) })
        set(soloTested, '')
      }
      set(view, read(returnView))
      set(returnView, '')
    }
    tell(reply.message)
  }, '正在保存 API…')
}

async function refreshCodexModels() {
  const request = ++modelRequest
  set(codexModels, [])
  try {
    const result = await plugin.request('codex-models')
    if (request === modelRequest && result?.models?.length) set(codexModels, result.models)
  } catch { /* Orca may still be starting. Keep the built-in options and manual entry. */ }
}

function refresh(announce = true) {
  return perform(async () => {
    const reply = await plugin.request('catalog')
    set(effortModels, reply.effortModels || {})
    void refreshCodexModels()
    const previous = read(profiles)
    set(profiles, reply.profiles)
    if (reply.standalone) set(standaloneOptions, reply.standalone)
    loadMedia(reply.media)
    set(defaults, reply.roles)
    set(probeResults, {})
    set(chatPermissions, reply.chatPermissions || {})
    if (!read(project)) {
      set(roles, reply.roles)
      set(surface, reply.surface || 'chat')
      applyProject(reply.project)
    } else {
      if (reply.project.path === read(project)) applyProject(reply.project)
      set(roles, Object.fromEntries(Object.entries(reply.roles).map(([role, fallback]) => {
        const saved = read(roles)[role]
        const current = reply.profiles.find(card => card.id === saved?.profile)
        const old = previous.find(card => card.id === saved?.profile)
        if (!current) return [role, fallback]
        if (old?.models[0] === saved.model && current.models[0]) {
          return [role, { ...saved, model: current.models[0] }]
        }
        return [role, saved]
      })))
    }
    tell(announce ? '配置已刷新。' : '')
  }, '正在读取供应商…')
}

function pick(role, profile) {
  const card = read(profiles).find(item => item.id === profile)
  if (read(editing) === role) openEditor(role)
  const model = role === 'main' && card?.mainDefault ? card.mainDefault : card?.models[0] || ''
  set(roles, { ...read(roles), [role]: { profile, model } })
  set(manualModel, '')
}

function setModel(role, model) {
  set(roles, { ...read(roles), [role]: { ...read(roles)[role], model } })
}

function testRole(role, row) {
  const label = names[role]
  return perform(async () => {
    set(probeResults, { ...read(probeResults), [role]: null })
    const result = await job('probe', { ...row, role })
    set(probeResults, { ...read(probeResults), [role]: row })
    tell(`${label} · ${result.message}`)
  }, `正在测试${label}所选线路…`)
}

function applyRoleRoute(role, choice) {
  return perform(async () => {
    const answer = await job('apply-role-route', { project: read(project), role, choice })
    applyProject(answer.project)
    const applied = activeCard(answer.project.roles[role], role)
    if (applied) set(roles, { ...read(roles), [role]: { profile: applied.id, model: answer.project.roles[role].model } })
    set(savedChanges, { ...read(savedChanges), [role]: '' })
    if (read(restartConfirm)?.role === role) set(restartConfirm, null)
    set(expandedRole, '')
    set(advancedRole, '')
    set(packet, null)
    tell(answer.message)
  }, `正在为${names[role]}验证新线路…`)
}

function restartRole(selection) {
  return perform(async () => {
    const answer = await job('restart-role', selection)
    set(inspected, answer.project)
    set(restartConfirm, null)
    tell(answer.message)
  }, `正在重启${names[selection.role]}会话…`)
}

function showSavedKey(card, role = '') {
  const binding = read(inspected)
  const projectPath = binding?.path === read(project) && binding.bound ? binding.path : ''
  return perform(async () => tell((await job('show-api-key', { profile: card.id, role, project: projectPath })).message),
    '请在本机窗口查看已保存的 Key。')
}

function setChatPermission(role, mode) {
  return perform(async () => {
    const reply = await plugin.request('save-chat-permission', { role, mode })
    set(chatPermissions, reply.chatPermissions)
    tell(reply.message)
  }, '正在保存工具权限…')
}

function findModels() {
  return perform(async () => {
    const { preset, key, auth } = read(form)
    const reply = await job('relay-models', { preset, key, auth })
    set(discovered, reply.models)
    if (!read(form).model) formField('model', reply.models[0])
    tell(`中转返回 ${reply.models.length} 个模型。`)
  }, '正在读取中转模型…')
}

function apiForm(target, api, pending, card) {
  const levels = effortChoices(api.agent, api.model)
  const shared = target === 'shared'
  const options = read(profiles).filter(item => item.preset && !item.role)
  const keep = card?.ready && card.agent === api.agent && card.endpoint === api.endpoint.trim().replace(/\/+$/, '') &&
    (api.agent === 'codex' || card.auth === api.auth)
  const listed = read(discovered)
  return <Stack gap="sm">
    <Select label={shared ? '供应商与协议' : '从共享配置预填'} value={api.base} disabled={pending}
      onChange={id => loadForm(options.find(item => item.id === id))}
      options={[...(card?.role ? [{ value: card.id, label: card.label }] : []),
        ...options.map(item => ({ value: item.id, label: item.label }))]} />
    {api.agent === 'claude' && <Select label="认证方式" value={api.auth} onChange={value => {
      set(discovered, [])
      set(form, { ...read(form), auth: value, key: '' })
    }} disabled={pending}
      options={[{ value: 'ANTHROPIC_AUTH_TOKEN', label: 'Bearer Token' }, { value: 'ANTHROPIC_API_KEY', label: 'x-api-key（Anthropic）' }]} />}
    <Input label="Base URL" value={api.endpoint} onChange={value => formField('endpoint', value)} disabled={pending || shared} />
    <Input label="模型 ID" value={api.model} onChange={value => formField('model', value)} disabled={pending} />
    <Input label="API Key" type="password" value={api.key} onChange={value => { set(discovered, []); formField('key', value) }} disabled={pending}
      placeholder={keep ? '留空沿用已配置的 Key' : '输入此地址的 API Key'} />
    {shared && api.preset.startsWith('relay-') && <Stack gap="xs">
      <Button variant="ghost" disabled={pending || (!api.key && !keep)} onPress={findModels}>读取中转模型</Button>
      {listed.length > 0 && <Select label="中转可用模型" value={listed.includes(api.model) ? api.model : ''}
        options={listed.map(value => ({ value, label: value }))} onChange={value => formField('model', value)} disabled={pending} />}
    </Stack>}
    {levels.length > 0 ? <Select label="初始推理强度" value={api.effort || 'default'} disabled={pending}
      onChange={value => formField('effort', value === 'default' ? '' : value)}
      options={[{ value: 'default', label: '自动' }, ...levels.map(value => ({ value, label: value === 'none' ? '关闭' : value }))]} />
      : api.model.trim() && <Text size="xs" muted>暂未查到可调档位，沿用渠道默认。</Text>}
    {!shared && api.agent === 'codex' && <Stack gap="sm">
      <Input label="上下文窗口（可选，token）" value={api.contextWindow} onChange={value => formField('contextWindow', value)} disabled={pending}
        placeholder="留空跟随客户端默认" />
    </Stack>}
    <Actions>
      <Button variant="solid" tone="accent" disabled={pending} onPress={saveApi}>{shared ? '保存共享 API' : '保存角色配置'}</Button>
      {shared && <Button variant="outline" disabled={pending || !keep || !api.model || !!api.key}
        onPress={() => perform(async () => tell((await job('probe', { profile: card.id, model: api.model })).message),
          '正在测试已保存的 API…')}>测试已保存配置</Button>}
      {shared && card?.ready && <Button variant="ghost" disabled={pending}
        onPress={() => showSavedKey(card)}>查看已保存 Key</Button>}
      <Button variant="ghost" disabled={pending} onPress={() => openEditor(target)}>取消</Button>
    </Actions>
  </Stack>
}

function launch(action) {
  const messages = {
    resume: '正在打开原团队…',
    'switch-chat': '正在检查原团队是否可以切换…',
    'recover-team': '正在核对已有团队绑定…',
    'resume-receiver': '正在恢复团队接收器…',
    start: read(surface) === 'chat' ? '正在创建 Orca 聊天标签…' : '正在启动 Orca 角色终端…',
  }
  const checking = action === 'start' && !read(inspected)
  return perform(async () => {
    if (checking) {
      const reply = await plugin.request('inspect', { project: read(project) })
      if (reply.project.bound) {
        applyProject(reply.project)
        action = 'resume'
      } else {
        set(project, reply.project.path)
        set(inspected, reply.project)
      }
      tell(messages[action])
    }
    const answer = await job(action, { project: read(project), roles: read(roles), surface: read(surface) })
    applyProject(answer.project, action === 'recover-team')
    tell(answer.message)
  }, checking ? '正在检查项目目录…' : messages[action])
}

function projectCard(binding, pending) {
  const dir = read(project)
  const selected = read(roles)
  const cards = read(profiles)
  const ready = Object.keys(names).every(role => selected[role]?.model?.trim()
    && cards.some(card => card.id === selected[role].profile && card.ready))
  const bound = Boolean(binding?.bound)
  const mode = read(surface)
  const projectStatus = bound ? '已有团队' : binding ? '新项目' : null
  return <PanelSection title="研究项目" accessory={projectStatus && <Badge>{projectStatus}</Badge>}>
    <Input label="研究项目文件夹" labelHidden value={dir} onChange={changeProject}
      onSubmit={checkProject} placeholder={'例如 D:\\Research\\课题一'} disabled={pending} />
    <Actions>
      <Button variant="solid" tone="accent" icon={bound ? 'open-external' : 'play'}
        disabled={pending || !dir || (!bound && !ready)}
        onPress={() => launch(bound ? 'resume' : 'start')}>{bound ? '打开团队' : '启动团队'}</Button>
      <Button variant="outline" icon="folder" disabled={pending} onPress={chooseFolder}>浏览目录</Button>
      <Button variant="ghost" disabled={pending} onPress={useCurrentProject}>使用当前工作区</Button>
    </Actions>
    {binding?.receiver === 'running' && <Text size="xs" muted>团队接收器运行中</Text>}
    {(binding?.receiver === 'disabled' || binding?.receiver === 'stopped') &&
      <Box background="warning" border="warning" radius="sm" padding="sm" gap="xs">
        <Text size="sm" weight="semibold">{binding.receiver === 'disabled' ? '团队接收器已停用' : '团队接收器未运行'}</Text>
        <Text size="xs">恢复后可继续收取任务回报。</Text>
        <Actions><Button variant="outline" icon="play" size="sm" disabled={pending}
          onPress={() => launch('resume-receiver')}>{binding.receiver === 'disabled' ? '启用接收器' : '恢复接收器'}</Button></Actions>
      </Box>}
    <Collapsible title="项目工具" disabled={pending}>
      <Actions>
        <Button variant="outline" size="sm" disabled={pending || !dir} onPress={checkProject}>检查目录</Button>
        {binding?.canRecoverTeam && <Button variant="outline" size="sm" disabled={pending}
          onPress={() => launch('recover-team')}>恢复已有会话绑定</Button>}
        {binding?.canSwitchToChat && <Button variant="outline" size="sm" disabled={pending || !ready || Boolean(read(editing))}
          onPress={() => launch('switch-chat')}>团队切换为原生对话</Button>}
      </Actions>
    </Collapsible>
    {!bound && <Collapsible title="启动方式" description={mode === 'chat' ? 'Orca 原生对话' : 'Orca 终端'} disabled={pending}>
      <Select label="交互界面" value={mode} onChange={value => set(surface, value)} disabled={pending}
        options={[{ value: 'chat', label: 'Orca 原生对话' }, { value: 'terminal', label: 'Orca 终端' }]} />
    </Collapsible>}
    {!bound && binding && !binding.exists && <Text muted size="xs">启动时会创建这个项目目录。</Text>}
  </PanelSection>
}

function modelControl(field, label, card, model, pending, onChange, placeholder = '输入模型 ID') {
  const live = card?.source === 'official' && card.agent === 'codex' ? read(codexModels) : []
  const choices = live.length ? live : card?.models
  if (card?.source !== 'official' || read(manualModel) === field || !choices?.length) {
    return <Input label={label} value={model} placeholder={placeholder} disabled={pending} onChange={onChange} />
  }
  const models = Array.from(new Set([...choices, model].filter(Boolean)))
  return <Select label={label} value={model} disabled={pending}
    options={[...models.map(value => ({ value, label: value })), { value: '__manual__', label: '手动输入模型 ID…' }]}
    onChange={value => value === '__manual__' ? set(manualModel, field) : onChange(value)} />
}

function roleDetails(role, row, previous, card, changed, pending) {
  const label = names[role]
  const cards = read(profiles)
  const eligible = cards.filter(item => !item.role || item.role === role)
  const includeUnconfigured = read(showUnconfigured)
  const available = eligible.filter(item => item.ready || includeUnconfigured || item.id === row.profile)
  const tested = read(probeResults)[role]
  const passed = tested?.profile === row.profile && tested.model === row.model
  const ready = Boolean(card?.ready && row.model.trim())
  const edit = read(editing) === role
  const advanced = read(advancedRole) === role
  const levels = effortChoices(card?.agent, row.model)
  const checkClaude = role === 'engineer' && card?.nativeEngineer
  const nativeEngineer = checkClaude && !changed && previous?.chatAgent === 'claude'
  const showPermission = !nativeEngineer && (previous?.chatAgent === 'pi'
    || Boolean(card?.preset && (previous?.canApplyRoute || !previous && read(surface) === 'chat')))
  const visiblePacket = read(packet)
  return <Stack gap="sm">
    <FieldPair>
      <Select label={`${label}供应商`} value={row.profile} disabled={pending} onChange={value => pick(role, value)}
        options={available.map(item => ({ value: item.id,
          label: `${item.label}${eligible.filter(other => item.label === other.label).length > 1 ? ` · ${item.models[0] || item.id.slice(-6)}` : ''}${item.ready ? '' : '（待配置）'}` }))} />
      {modelControl(role, `${label}模型`, card, row.model, pending, value => setModel(role, value))}
    </FieldPair>
    {card?.preset && levels.length > 0 && <Text size="xs" muted>{`${checkClaude && (!previous || changed) ? 'Orca' : nativeEngineer ? 'Claude Code' : 'Pi'} 原生对话可调 · ${levels.join(' / ')}`}</Text>}
    {!card?.ready && card?.preset && <Button variant="outline" size="sm" disabled={pending || edit}
      onPress={() => { set(advancedRole, role); openEditor(role) }}>配置 API Key</Button>}
    <Actions>
      {previous?.canApplyRoute && changed && <Button variant="solid" tone="accent" size="sm" disabled={pending || edit || !ready}
        onPress={() => applyRoleRoute(role, row)}>{`应用到${label}`}</Button>}
      <Button variant="outline" size="sm" disabled={pending || !ready} onPress={() => testRole(role, row)}>测试线路</Button>
      {passed && <Badge tone="success">测试通过</Badge>}
    </Actions>
    {previous && changed && <Text size="xs" muted>{previous.canApplyRoute ? '应用后会为此角色打开新对话。' : '可在新团队中选择这条主控线路。'}</Text>}
    <Collapsible title="高级设置" open={advanced} onChange={open => set(advancedRole, open ? role : '')} disabled={pending}>
      <Stack gap="sm">
        {!changed && previous?.chatAgent === 'pi' && levels.length > 0 && <Stack gap="xs">
          <Actions><Button variant="outline" size="sm" disabled={pending} icon="refresh"
            onPress={() => perform(async () => {
              const result = await job('refresh-efforts', { project: read(project), role, sessionId: previous.sessionId })
              tell(result.message)
            }, '正在核对原对话的推理档位…')}>刷新推理档位</Button></Actions>
          <Text muted size="xs">若档位过期，会重连空闲的原会话。请先保存草稿。</Text>
        </Stack>}
        {checkClaude && levels.length > 0 && <Text muted size="xs">Claude Code 未列出对应档位时，应用线路会用 Pi 打开同一 API 的原生对话。</Text>}
        {nativeEngineer && <Text muted size="xs">工具权限在 Orca 的 Claude 对话输入框中设置。若档位缺失，请重连当前线路。</Text>}
        {eligible.some(item => !item.ready && item.id !== row.profile) && <Button variant="ghost" size="sm" disabled={pending}
          onPress={() => set(showUnconfigured, !includeUnconfigured)}>{includeUnconfigured ? '隐藏待配置供应商' : '显示待配置供应商'}</Button>}
        {showPermission && <Select label={`${label}工具权限`} value={read(chatPermissions)[role] || 'inherit'}
          onChange={mode => setChatPermission(role, mode)} disabled={pending}
          options={[{ value: 'inherit', label: '沿用 Pi 权限' }, { value: 'ask', label: '确认修改和命令' },
            { value: 'readonly', label: '只读工具' }]} />}
        {previous?.endpoint && <Text muted size="xs">{`当前端点 · ${previous.endpoint}`}</Text>}
        {card?.preset && <Row gap="xs" wrap>
          <Button variant="outline" size="sm" disabled={pending} onPress={() => openEditor(role)}>
            {edit ? '收起角色 API' : '角色 API 设置'}
          </Button>
          {card.ready && <Button variant="ghost" size="sm" disabled={pending} onPress={() => showSavedKey(card, role)}>查看已保存 Key</Button>}
        </Row>}
        {edit && apiForm(role, read(form), pending, cards.find(item => item.id === read(form).base))}
        {previous?.canApplyRoute && !changed && <Button variant="ghost" size="sm" disabled={pending || edit || !ready}
          onPress={() => applyRoleRoute(role, row)}>重连当前线路</Button>}
        {previous?.delivery === 'visible_notice' && <Button variant="ghost" size="sm" disabled={pending}
          onPress={() => perform(async () => {
            const answer = await plugin.request('role-prompt', { project: read(project), role })
            set(packet, { role, text: answer.prompt })
            tell('已读取工作包提示。')
          }, '正在读取工作包…')}>查看工作包提示</Button>}
        {visiblePacket?.role === role && <Textarea label={`${label}工作包提示`} value={visiblePacket.text} rows={4} />}
      </Stack>
    </Collapsible>
  </Stack>
}

function roleRow(role, previous, pending) {
  const row = read(roles)[role] || { profile: '', model: '' }
  const card = read(profiles).find(item => item.id === row.profile)
  const source = activeCard(previous, role)
  const changed = Boolean(previous && (row.model !== previous.model || row.profile !== source?.id
    || (previous.endpoint && card?.endpoint !== previous.endpoint) || read(savedChanges)[role] === row.profile))
  const open = read(expandedRole) === role
  const confirmation = read(restartConfirm)
  const sourceLabel = previous?.provider || card?.label || '选择供应商'
  const details = previous && [previous.surface === 'chat' ? '原生对话' : '终端',
    previous.chatEffort && `启动时 ${previous.chatEffort}`].filter(Boolean).join(' · ')
  return <Stack gap="sm">
    <Box direction="row" align="center" justify="between" gap="sm">
      <Box minWidth={0} grow gap="xs">
        <Row gap="xs" align="center" wrap>
          <Text weight="semibold" size="sm">{names[role]}</Text>
          {changed && <Badge tone="warning">{previous.canApplyRoute ? '待应用' : '线路已改'}</Badge>}
          {!previous && card && !card.ready && <Badge tone="warning">待配置</Badge>}
          {previous && !previous.verified && <Badge tone="warning">待验证</Badge>}
        </Row>
        <Row gap="xs" align="center" wrap>
          <Text weight="medium">{previous?.model || row.model || '选择模型'}</Text>
          {details && <Text size="xs" muted>{details}</Text>}
        </Row>
        <Text size="xs" muted>{sourceLabel}</Text>
      </Box>
      <Box direction="row" align="center" gap="xs" shrink={false}>
        {previous?.canRestartChat && <IconButton variant="ghost" icon="refresh" label={`重启${names[role]}`} size="sm" disabled={pending}
          onPress={() => set(restartConfirm, { role, project: read(project), sessionId: previous.sessionId })} />}
        <Button variant={open ? 'ghost' : 'outline'} size="sm" disabled={pending || !card}
          tooltip={`配置${names[role]}`} onPress={() => openRole(role)}>{open ? '收起' : '配置'}</Button>
      </Box>
    </Box>
    {previous?.canRestartChat && confirmation?.role === role && confirmation.project === read(project)
      && confirmation.sessionId === previous.sessionId && <Box background="warning" border="warning" radius="sm" padding="sm" gap="xs">
      <Text weight="semibold" size="sm">{`重启${names[role]}会话`}</Text>
      <Text size="xs">新会话验证通过后会接替该角色。旧会话的当前操作将在交接时停止。</Text>
      <Actions>
        <Button variant="solid" tone="accent" size="sm" disabled={pending}
          onPress={() => restartRole(confirmation)}>{`确认重启${names[role]}`}</Button>
        <Button variant="ghost" size="sm" disabled={pending} onPress={() => set(restartConfirm, null)}>取消</Button>
      </Actions>
    </Box>}
    {open && <Box background="muted" radius="sm" padding="sm">{roleDetails(role, row, previous, card, changed, pending)}</Box>}
  </Stack>
}

function apiManagement(pending) {
  const cards = read(profiles)
  const shared = cards.filter(card => card.preset && !card.role && card.ready)
  const editingShared = read(editing) === 'shared'
  if (editingShared) {
    return <PanelSection title="编辑共享 API">
      {apiForm('shared', read(form), pending, cards.find(card => card.id === read(form).base))}
    </PanelSection>
  }
  return <PanelSection title="共享 API" accessory={<IconButton icon="refresh" label="刷新配置" size="sm"
    variant="ghost" disabled={pending} onPress={() => refresh()} />}>
    <Text size="xs" muted>{shared.length ? '已保存的 Key 可供多个角色复用。角色专用 Key 在角色的高级设置里配置。'
      : '保存一个共享 Key 后，多个角色可以选用同一条线路。'}</Text>
    {shared.map((card, index) => <Stack key={card.id} gap="sm">
      {index > 0 && <Separator />}
      <Box direction="row" gap="sm" align="center" justify="between">
        <Box grow minWidth={0} gap="xs">
          <Text weight="semibold" size="sm">{card.label}</Text>
          <Text muted size="xs">{card.models[0] || card.endpoint}</Text>
        </Box>
        <Button variant="outline" size="sm" disabled={pending}
          tooltip={`编辑 ${card.label}`} onPress={() => openEditor('shared', card)}>编辑配置</Button>
      </Box>
    </Stack>)}
    <Actions><Button variant="solid" tone="accent" icon="add" disabled={pending || !cards.length}
      onPress={() => openEditor('shared')}>配置共享 API</Button></Actions>
  </PanelSection>
}

function newProfileModel(cards, id) {
  return cards.find(card => card.id === id)?.models[0] || ''
}

function soloChoice() {
  const settings = read(solo)
  const client = read(standaloneOptions).find(item => item.id === settings.harness)
  const channel = client?.channels.find(item => item.id === settings.channel)
  const all = read(profiles)
  const cards = (channel?.profiles || []).map(id => all.find(card => card.id === id)).filter(Boolean)
  const selected = channel?.id === 'aiping' ? undefined : cards.find(item => item.id === settings.profile)
  const card = selected ||
    cards.find(item => !item.role && item.ready) || cards.find(item => !item.role)
  const model = settings.model ?? (card?.models[0] ||
    (settings.harness === 'codex' && settings.channel === 'official' ? all.find(item => item.mainDefault)?.mainDefault : '') || '')
  const directory = (settings.directory ?? read(project)).trim()
  const modes = channel?.surfaces || []
  const mode = modes.includes(settings.surface) ? settings.surface : modes[0]
  const payload = { harness: settings.harness, channel: settings.channel, profile: card?.id || '', model: model.trim(),
    directory, surface: mode }
  return { settings, client, channel, cards, card, model, modes, payload }
}

function updateSolo(update) {
  if (update.harness || update.channel) set(manualModel, '')
  set(solo, { ...read(solo), ...update })
  set(soloTested, '')
  tell('')
}

function soloFolder() {
  return perform(async () => {
    const reply = await job('choose-folder', { standalone: true })
    if (reply.directory) {
      updateSolo({ directory: reply.directory })
    } else tell('')
  }, '请选择工作文件夹…')
}

function editSoloApi(card) {
  set(editing, '')
  openEditor('shared', card)
  set(returnView, 'solo')
  set(view, 'api')
}

function standaloneAction(action, payload) {
  const test = action === 'standalone-test'
  return perform(async () => {
    const result = await job(action, payload)
    if (test) set(soloTested, JSON.stringify(payload))
    tell(result.message)
  }, test ? '正在测试模型线路…' : '正在打开 Orca 会话…')
}

function standalonePanel(pending) {
  const { settings, client, channel, card, cards, model, modes, payload } = soloChoice()
  const clients = read(standaloneOptions)
  if (!client || !channel) return <Spinner label="正在读取客户端配置…" />
  const official = channel.id === 'official'
  const levels = effortChoices(card?.agent, model)
  const officialCodex = official && client.id === 'codex'
    ? read(profiles).find(item => item.source === 'official' && item.agent === 'codex') : null
  const ready = official || Boolean(card?.ready && model.trim())
  const tested = read(soloTested) === JSON.stringify(payload)
  const officialAccount = settings.harness === 'claude' ? 'Claude 官方登录' :
    settings.harness === 'pi' ? 'Pi 中的 ChatGPT 登录' : 'ChatGPT 官方登录'
  return <Stack gap="sm">
    <PanelSection title="工作目录">
      <Input label="工作文件夹" labelHidden value={settings.directory ?? read(project)} disabled={pending}
        onChange={value => updateSolo({ directory: value })} placeholder={'例如 D:\\Research\\课题一'} />
      <Actions><Button variant="outline" icon="folder" disabled={pending} onPress={soloFolder}>浏览目录</Button></Actions>
    </PanelSection>
    <PanelSection title="对话配置">
      <FieldPair>
        <Select label="客户端" value={client.id} disabled={pending}
          options={clients.map(item => ({ value: item.id, label: item.label }))}
          onChange={harness => updateSolo({ harness, profile: '', model: null })} />
        <Select label="渠道" value={channel.id} disabled={pending}
          options={client.channels.map(item => ({ value: item.id, label: item.label }))}
          onChange={channel => updateSolo({ channel, profile: '', model: null })} />
      </FieldPair>
      {!official && channel.id !== 'aiping' && cards.length > 1 && <Select label="API 配置" value={card?.id || ''} disabled={pending}
        options={cards.map(item => ({ value: item.id, label: `${item.label}${item.ready ? '' : '（待配置）'}` }))}
        onChange={profile => updateSolo({ profile, model: null })} />}
      <FieldPair>
        {modelControl('solo', '模型 ID', officialCodex, model, pending, value => updateSolo({ model: value }),
          official ? '使用客户端目录中的模型' : '输入渠道提供的模型 ID')}
        <Select label="打开方式" value={payload.surface} disabled={pending}
          options={[{ value: 'chat', label: '原生对话', disabled: !modes.includes('chat') }, { value: 'terminal', label: '终端' }]}
          onChange={surface => updateSolo({ surface })} />
      </FieldPair>
      <Text muted size="xs">{official ? officialAccount : card?.endpoint}</Text>
      {payload.surface === 'chat' && !official && levels.length > 0 &&
        <Text muted size="xs">{`对话框中可调 · ${levels.join(' / ')}`}</Text>}
      {!official && client.id !== 'pi' && payload.surface === 'chat' &&
        <Text muted size="xs">使用中转专用的 Orca 原生对话窗口。</Text>}
      <Actions>
        <Button variant="solid" tone="accent" icon="open-external" disabled={pending || !payload.directory || !ready}
          onPress={() => standaloneAction('standalone-launch', payload)}>在 Orca 打开</Button>
        {!official && card?.ready && <Button variant="outline" disabled={pending || !ready}
          onPress={() => standaloneAction('standalone-test', payload)}>测试线路</Button>}
        {!official && card && !card.role && <Button variant="ghost" disabled={pending}
          onPress={() => editSoloApi(card)}>{card.ready ? '编辑 API' : '配置 API Key'}</Button>}
        {tested && <Badge tone="success">测试通过</Badge>}
      </Actions>
    </PanelSection>
  </Stack>
}

function configureMedia(id) {
  set(editing, '')
  openEditor('shared', read(profiles).find(card => card.id === id && !card.role))
  set(returnView, 'media')
  set(view, 'api')
}

function startMedia(payload) {
  return perform(async () => tell((await job('media-launch', payload)).message), '正在打开 Orca 媒体对话…')
}

async function browseMedia() {
  let folder
  await perform(async () => {
    folder = (await job('choose-folder', { media: true })).directory
    tell('')
  }, '请选择媒体项目文件夹…')
  return folder
}

export function setup(ctx) {
  void refresh(false)
  let workspaceId = null
  ctx.subscriptions.push(on('workspace.changed', ({ context }) => {
    const id = context?.workspaceId || ''
    if (id === workspaceId) return
    workspaceId = id
    if (read(view) === 'media') void openMedia(read(project))
  }))
}

export default function Panel() {
  const status = read(note)
  const pending = read(busy)
  const binding = read(inspected)?.path === read(project) ? read(inspected) : null
  const active = read(view)
  return <Stack gap="sm">
    <Box paddingX="xs" maxWidth="100%" scroll="x">
      <Tabs label="SuperARIS 面板" value={active} onChange={value => {
        if (!read(busy)) tell('')
        set(view, value)
        if (value === 'media') void openMedia(read(project))
      }}>
        <Tab value="team" label="团队" icon="layers" />
        <Tab value="solo" label="对话" icon="bot" />
        <Tab value="media" label="媒体" icon="play" />
        <Tab value="api" label="API" icon="settings" />
      </Tabs>
    </Box>
    <Box gap="sm" paddingX="xs" paddingY="xs">
      {status.text && (status.error
        ? <Callout tone="danger" title="操作失败">{status.text}</Callout>
        : <Box padding="sm" radius="sm" background={pending ? 'muted' : 'success'}>
          {pending ? <Spinner label={status.text} /> : <Text size="sm">{status.text}</Text>}
        </Box>)}
      {active === 'api' ? apiManagement(pending) : active === 'solo' ? standalonePanel(pending) :
        active === 'media' ? mediaPanel(pending, startMedia, configureMedia, browseMedia, read(standaloneOptions), read(profiles)) : <>
        {projectCard(binding, pending)}
        <PanelSection title={binding?.bound ? '当前角色' : '团队配置'}>
          {Object.keys(names).map((role, index) => <Stack key={role} gap="sm">
            {index > 0 && <Separator />}
            {roleRow(role, binding?.roles?.[role], pending)}
          </Stack>)}
        </PanelSection>
      </>}
    </Box>
  </Stack>
}
