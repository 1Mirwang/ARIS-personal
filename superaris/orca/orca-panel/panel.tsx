import { atom, read, set, plugin, Badge, Callout, Card, Collapsible, Heading, Text, Stack, Row,
  Input, Textarea, Select, Button, Separator, Tabs, Tab } from 'orca'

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
const advancedRole = atom('')
const showUnconfigured = atom(false)
const manualModel = atom('')
const probeResults = atom({})
const savedChanges = atom({})
const packet = atom(null)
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

function applyProject(info) {
  if (!info) return
  if (read(inspected)?.path !== info.path) {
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

function formField(key, value) { set(form, { ...read(form), [key]: value }) }

function loadForm(card, model = card?.models[0] || '') {
  set(discovered, [])
  set(form, card ? { ...blank, base: card.id, preset: card.preset || '', agent: card.agent,
    endpoint: card.endpoint || '', model, auth: card.auth || blank.auth, effort: card.effort || '',
    contextWindow: String(card.contextWindow ?? '') } : blank)
}

function openEditor(target, preferred) {
  if (read(editing) === target && (!preferred || read(form).base === preferred.id)) {
    set(form, blank)
    set(editing, '')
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
    tell(reply.message)
  }, '正在保存 API…')
}

function refresh(announce = true) {
  return perform(async () => {
    const reply = await plugin.request('catalog')
    const previous = read(profiles)
    set(profiles, reply.profiles)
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
    set(expandedRole, '')
    set(advancedRole, '')
    set(packet, null)
    tell(answer.message)
  }, `正在为${names[role]}验证新线路…`)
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
    {!shared && api.agent === 'codex' && <Stack gap="sm">
      <Select label="推理强度（可选）" value={api.effort || 'default'} onChange={value => formField('effort', value === 'default' ? '' : value)} disabled={pending}
        options={[{ value: 'default', label: '跟随客户端默认' }, ...['none', 'minimal', 'low', 'medium', 'high', 'xhigh'].map(value => ({ value, label: value }))]} />
      <Input label="上下文窗口（可选，token）" value={api.contextWindow} onChange={value => formField('contextWindow', value)} disabled={pending}
        placeholder="留空跟随客户端默认" />
    </Stack>}
    <Row gap="xs">
      <Button tone="accent" disabled={pending} onPress={saveApi}>{shared ? '保存共享 API' : '保存角色配置'}</Button>
      {shared && <Button variant="ghost" disabled={pending || !keep || !api.model || !!api.key}
        onPress={() => perform(async () => tell((await job('probe', { profile: card.id, model: api.model })).message),
          '正在测试已保存的 API…')}>测试已保存的 Key</Button>}
      <Button variant="ghost" disabled={pending} onPress={() => openEditor(target)}>取消</Button>
    </Row>
    {shared && card?.ready && <Button variant="ghost" size="sm" disabled={pending}
      onPress={() => showSavedKey(card)}>查看已保存 Key</Button>}
  </Stack>
}

function launch(action) {
  const message = {
    resume: '正在打开原团队…',
    'switch-chat': '正在检查原团队是否可以切换…',
    start: read(surface) === 'chat' ? '正在创建 Orca 聊天标签…' : '正在启动 Orca 角色终端…',
  }[action]
  return perform(async () => {
    if (action === 'start' && !read(inspected)) {
      const reply = await plugin.request('inspect', { project: read(project) })
      if (reply.project.bound) {
        applyProject(reply.project)
        action = 'resume'
      } else {
        set(project, reply.project.path)
        set(inspected, reply.project)
      }
    }
    const answer = await job(action, { project: read(project), roles: read(roles), surface: read(surface) })
    applyProject(answer.project)
    tell(answer.message)
  }, message)
}

function projectCard(binding, pending) {
  const dir = read(project)
  const selected = read(roles)
  const cards = read(profiles)
  const ready = Object.keys(names).every(role => selected[role]?.model?.trim()
    && cards.some(card => card.id === selected[role].profile && card.ready))
  const bound = Boolean(binding?.bound)
  const mode = read(surface)
  return <Card>
    <Stack gap="sm">
      <Row justify="between" align="center" wrap>
        <Text weight="semibold">研究项目</Text>
        <Badge tone={bound ? 'accent' : 'neutral'}>{bound ? '已有团队' : binding ? '新项目' : '待检查'}</Badge>
      </Row>
      <Input label="研究项目文件夹" labelHidden value={dir} onChange={changeProject}
        onSubmit={checkProject} placeholder={'例如 D:\\Research\\课题一'} disabled={pending} />
      <Row gap="xs" wrap>
        <Button variant="solid" tone="accent" disabled={pending || !dir || (!bound && !ready)}
          onPress={() => launch(bound ? 'resume' : 'start')}>{bound ? '打开团队' : '启动团队'}</Button>
        <Button variant="outline" disabled={pending} onPress={chooseFolder}>浏览目录</Button>
        <Button variant="ghost" disabled={pending || !dir} onPress={checkProject}>检查目录</Button>
      </Row>
      {!bound && <Collapsible title="启动方式" description={mode === 'chat' ? 'Orca 原生对话' : 'Orca 终端'} disabled={pending}>
        <Select label="交互界面" value={mode} onChange={value => set(surface, value)} disabled={pending}
          options={[{ value: 'chat', label: 'Orca 原生对话' }, { value: 'terminal', label: 'Orca 终端' }]} />
      </Collapsible>}
      {binding?.canSwitchToChat && <Button variant="outline" size="sm" disabled={pending || !ready || Boolean(read(editing))}
        onPress={() => launch('switch-chat')}>团队切换为原生对话</Button>}
      {!bound && binding && !binding.exists && <Text muted size="xs">启动时会创建这个项目目录。</Text>}
    </Stack>
  </Card>
}

function modelControl(role, card, row, pending) {
  const label = `${names[role]}模型`
  if (card?.source !== 'official' || read(manualModel) === role || !card.models.length) {
    return <Input label={label} value={row.model} placeholder="输入模型 ID" disabled={pending}
      onChange={value => setModel(role, value)} />
  }
  const models = Array.from(new Set([...card.models, row.model].filter(Boolean)))
  return <Select label={label} value={row.model} disabled={pending}
    options={[...models.map(value => ({ value, label: value })), { value: '__manual__', label: '手动输入模型 ID…' }]}
    onChange={value => value === '__manual__' ? set(manualModel, role) : setModel(role, value)} />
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
  const nativeEngineer = role === 'engineer' && card?.nativeEngineer
  const showPermission = !nativeEngineer && (previous?.chatAgent === 'pi'
    || Boolean(card?.preset && (previous?.canApplyRoute || !previous && read(surface) === 'chat')))
  const visiblePacket = read(packet)
  return <Stack gap="sm">
    <Separator />
    <Select label={`${label}供应商`} value={row.profile} disabled={pending} onChange={value => pick(role, value)}
      options={available.map(item => ({ value: item.id,
        label: `${item.label}${eligible.filter(other => item.label === other.label).length > 1 ? ` · ${item.models[0] || item.id.slice(-6)}` : ''}${item.ready ? '' : '（待配置）'}` }))} />
    {modelControl(role, card, row, pending)}
    {!card?.ready && card?.preset && <Button variant="outline" size="sm" disabled={pending || edit}
      onPress={() => { set(advancedRole, role); openEditor(role) }}>配置 API Key</Button>}
    <Row gap="xs" wrap align="center">
      <Button variant="outline" size="sm" disabled={pending || !ready} onPress={() => testRole(role, row)}>测试线路</Button>
      {passed && <Badge tone="success">测试通过</Badge>}
      {previous?.canApplyRoute && changed && <Button variant="solid" tone="accent" size="sm" disabled={pending || edit || !ready}
        onPress={() => applyRoleRoute(role, row)}>{`应用到${label}`}</Button>}
    </Row>
    {previous && changed && <Text size="xs" muted>{previous.canApplyRoute ? '应用后会为此角色打开新对话。' : '可在新团队中选择这条主控线路。'}</Text>}
    <Collapsible title="高级设置" open={advanced} onChange={open => set(advancedRole, open ? role : '')} disabled={pending}>
      <Stack gap="sm">
        {nativeEngineer && <Text muted size="xs">工具权限在 Orca 的 Claude 对话输入框中设置。</Text>}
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

function roleCard(role, previous, pending) {
  const row = read(roles)[role] || { profile: '', model: '' }
  const card = read(profiles).find(item => item.id === row.profile)
  const source = activeCard(previous, role)
  const changed = Boolean(previous && (row.model !== previous.model || row.profile !== source?.id
    || (previous.endpoint && card?.endpoint !== previous.endpoint) || read(savedChanges)[role] === row.profile))
  const open = read(expandedRole) === role
  return <Card key={role}>
    <Stack gap="xs">
      <Row justify="between" align="center" gap="xs" wrap>
        <Row gap="xs" align="center" wrap>
          <Text weight="semibold">{names[role]}</Text>
          {previous && <Badge tone="neutral">{previous.surface === 'chat' ? '原生对话' : '终端'}</Badge>}
          {changed && <Badge tone="warning">{previous.canApplyRoute ? '待应用' : '所选线路已改'}</Badge>}
          {!previous && card && !card.ready && <Badge tone="warning">待配置</Badge>}
        </Row>
        <Button variant={open ? 'outline' : 'ghost'} size="sm" disabled={pending || !card}
          onPress={() => openRole(role)}>{open ? '收起' : `配置${names[role]}`}</Button>
      </Row>
      <Text weight="medium">{previous?.model || row.model || '选择模型'}</Text>
      <Text size="xs" muted>{previous ? `${previous.provider}${previous.chatEffort ? ` · 推理 ${previous.chatEffort}` : ''}` : card?.label || '选择供应商'}</Text>
      {previous && !previous.verified && <Text size="xs" tone="warning">线路待验证</Text>}
      {open && roleDetails(role, row, previous, card, changed, pending)}
    </Stack>
  </Card>
}

function apiManagement(pending) {
  const cards = read(profiles)
  const shared = cards.filter(card => card.preset && !card.role && card.ready)
  const editingShared = read(editing) === 'shared'
  return <Stack gap="sm">
    <Row justify="between" align="center" wrap>
      <Heading level={3}>共享 API</Heading>
      <Button variant="ghost" size="sm" disabled={pending} onPress={() => refresh()}>刷新配置</Button>
    </Row>
    <Text size="sm" muted>共享 Key 可供三个角色选用。角色专用 Key 在对应角色的高级设置中配置。</Text>
    {shared.map(card => <Card key={card.id}>
      <Row justify="between" align="center" gap="xs" wrap>
        <Stack gap="xs"><Text weight="semibold">{card.label}</Text><Text muted size="xs">{card.models[0] || card.endpoint}</Text></Stack>
        <Button variant="ghost" size="sm" disabled={pending} onPress={() => openEditor('shared', card)}>编辑配置</Button>
      </Row>
    </Card>)}
    {editingShared ? <Card title="供应商配置">
      {apiForm('shared', read(form), pending, cards.find(card => card.id === read(form).base))}
    </Card> : <Row><Button variant="solid" tone="accent" disabled={pending || !cards.length} onPress={() => openEditor('shared')}>配置共享 API</Button></Row>}
  </Stack>
}

export function setup() { void refresh(false) }

export default function Panel() {
  const status = read(note)
  const pending = read(busy)
  const binding = read(inspected)?.path === read(project) ? read(inspected) : null
  return <Stack gap="md">
    <Tabs label="SuperARIS 面板" value={read(view)} onChange={value => set(view, value)}>
      <Tab value="team" label="研究团队" icon="layers" />
      <Tab value="api" label="API 管理" icon="settings" />
    </Tabs>
    {status.text && <Callout tone={status.error ? 'danger' : pending ? 'info' : 'success'}>{status.text}</Callout>}
    {read(view) === 'api' ? apiManagement(pending) : <Stack gap="md">
      {projectCard(binding, pending)}
      <Stack gap="sm">
        <Heading level={3}>{binding?.bound ? '当前角色' : '团队配置'}</Heading>
        {Object.keys(names).map(role => roleCard(role, binding?.roles?.[role], pending))}
      </Stack>
    </Stack>}
  </Stack>
}
