import { atom, read, set, plugin, Button, Callout, Collapsible, Input, RadioGroup, Select, Spinner, Stack, Text } from 'orca'
import { Actions, FieldPair, PanelSection } from './layout'

const catalog = atom(null)
const projects = atom([])
const selected = atom('')
const focusedProject = atom(null)
const projectRequest = atom(0)
const loadingProjects = atom(false)
const details = atom(null)
const error = atom('')
const form = atom('media-launch', { kind: 'image', profile: '', model: null, protocol: 'auto', harness: 'pi',
  chatChannel: '', chatProfile: '', chatModel: null }, { persist: 'plugin' })

export function loadMedia(info) { if (info) set(catalog, info) }

function edit(update) { set(form, { ...read(form), ...update }) }

async function selectProject(path) {
  set(selected, path)
  set(details, null)
  set(error, '')
  if (!path) return
  if (!read(projects).some(row => row.path === path)) {
    set(projects, [...read(projects), { path, label: path.split(/[\\/]/).filter(Boolean).pop() || path }])
  }
  try {
    const target = await plugin.request('media-target', { project: path })
    if (read(selected) === path) set(details, target)
  } catch (cause) {
    if (read(selected) === path) set(error, cause?.message || '无法读取项目。')
  }
}

export async function openMedia(preferred) {
  const request = read(projectRequest) + 1
  set(projectRequest, request)
  set(loadingProjects, true)
  try {
    const response = await plugin.request('media-projects', { preferred })
    if (read(projectRequest) !== request) return
    const current = response.current || ''
    const path = read(focusedProject) === current ? read(selected) || current : current
    set(focusedProject, current)
    set(projects, response.projects)
    await selectProject(path)
  } catch (cause) {
    if (read(projectRequest) === request) {
      set(focusedProject, null)
      await selectProject('')
      set(error, cause?.message || '无法读取 Orca 项目，请浏览本机文件夹。')
    }
  } finally {
    if (read(projectRequest) === request) set(loadingProjects, false)
  }
}

function chatChoice(settings, clients, profiles) {
  const client = clients.find(item => item.id === settings.harness) || clients[0]
  const channels = (client?.channels || []).filter(channel => channel.surfaces.includes('chat'))
  const choice = channels.find(channel => channel.id === settings.chatChannel) ||
    channels.find(channel => channel.id === 'aiping' && channel.profiles.some(id => profiles.some(card => card.id === id && card.ready))) || channels[0]
  const cards = (choice?.profiles || []).map(id => profiles.find(card => card.id === id)).filter(Boolean)
  const card = cards.find(item => item.id === settings.chatProfile) ||
    cards.find(item => !item.role && item.ready && item.agent === 'claude') ||
    cards.find(item => !item.role && item.ready) || cards.find(item => item.ready) || cards[0]
  const model = settings.chatModel ?? card?.models[0] ?? ''
  const ready = Boolean(choice && (choice.id === 'official' || (card?.ready && model.trim())))
  return { client, channels, choice, cards, card, model, ready }
}

function chatSettings(chat, pending, configure) {
  return <Collapsible title="对话线路" description={chat.choice?.label || ''} disabled={pending}>
    <Stack gap="sm">
      <Select label="对话渠道" value={chat.choice?.id || ''} disabled={pending}
        options={chat.channels.map(item => ({ value: item.id, label: item.label }))}
        onChange={chatChannel => edit({ chatChannel, chatProfile: '', chatModel: null })} />
      {chat.cards.length > 1 && <Select label="对话 API" value={chat.card?.id || ''} disabled={pending}
        options={chat.cards.map(item => ({ value: item.id, label: `${item.label}${item.ready ? '' : '（待配置）'}` }))}
        onChange={chatProfile => edit({ chatProfile, chatModel: null })} />}
      <Input label="对话模型 ID" value={chat.model} disabled={pending}
        placeholder="留空使用客户端默认模型" onChange={chatModel => edit({ chatModel })} />
      {chat.choice?.id !== 'official' && chat.client?.id !== 'pi' &&
        <Text muted size="xs">使用中转专用的 Orca 原生对话窗口。</Text>}
      {chat.card && !chat.card.ready && <Button variant="outline" size="sm" disabled={pending}
        onPress={() => configure(chat.card.id)}>配置此对话 API</Button>}
    </Stack>
  </Collapsible>
}

export function mediaPanel(pending, run, configure, browse, clients, profiles) {
  const info = read(catalog)
  if (!info) return <Spinner label="正在读取媒体配置…" />
  const settings = read(form)
  const project = read(selected)
  const target = read(details)
  const selecting = read(loadingProjects)
  const chat = chatChoice(settings, clients, profiles)
  const api = info.profiles.find(card => card.id === settings.profile) || info.profiles.find(card => card.ready) || info.profiles[0]
  const video = settings.kind === 'video'
  const choices = info.models[api?.route]?.[settings.kind] || []
  const suggested = choices[0]?.id || ''
  const model = settings.model ?? suggested
  const protocol = settings.protocol === 'auto' ? '' : settings.protocol
  const supportsLocalReference = api?.route === 'aiping' && (video || model.trim() === 'Doubao-Seedream-5.5')
  const ready = !pending && !selecting && Boolean(project && target && api?.ready && model.trim() && chat.ready)
  const payload = { project: target?.path, kind: settings.kind, profile: api?.id, model: model.trim(), protocol,
    chat: { harness: chat.client?.id, channel: chat.choice?.id, profile: chat.card?.id || '', model: chat.model.trim() } }
  return <Stack gap="sm">
    <PanelSection title="工作目录">
      <Select label="项目" labelHidden value={project} disabled={pending || selecting}
        placeholder="选择 Orca 项目" options={read(projects).map(row => ({ value: row.path, label: row.label }))}
        onChange={path => selectProject(path)} />
      {project && <Text muted size="xs">{project}</Text>}
      <Actions><Button variant="outline" icon="folder" disabled={pending || selecting}
        onPress={async () => { const chosen = await browse(); if (chosen) await selectProject(chosen) }}>浏览目录</Button></Actions>
      {read(error) && <Callout tone="danger" title="读取项目失败">{read(error)}</Callout>}
    </PanelSection>
    <PanelSection title="对话配置">
      <Select label="客户端" value={chat.client?.id || ''} disabled={pending}
        options={clients.map(item => ({ value: item.id, label: item.label }))}
        onChange={harness => edit({ harness, chatChannel: '', chatProfile: '', chatModel: null })} />
      {chatSettings(chat, pending, configure)}
    </PanelSection>
    <PanelSection title="生成配置">
      <RadioGroup label="媒体类型" labelHidden orientation="horizontal" value={settings.kind} disabled={pending}
        options={[{ value: 'image', label: '图片' }, { value: 'video', label: '视频' }]}
        onChange={kind => edit({ kind, model: null, protocol: 'auto' })} />
      <FieldPair>
        <Select label="生成 API" value={api?.id || ''} disabled={pending}
          options={info.profiles.map(card => ({ value: card.id, label: `${card.label}${card.ready ? '' : '（待配置）'}` }))}
          onChange={profile => edit({ profile, model: null, protocol: 'auto' })} />
        <Input label="媒体模型 ID" value={model} placeholder={suggested} disabled={pending}
          onChange={model => edit({ model })} />
      </FieldPair>
      {video && api?.route === 'aiping' && <Select label="视频接口" value={settings.protocol} disabled={pending}
        options={[{ value: 'auto', label: '按模型判断' }, { value: 'jimeng', label: '火山方舟 / 即梦' }, { value: 'vidu', label: 'Vidu' }]}
        onChange={protocol => edit({ protocol })} />}
      {target && <Stack gap="xs">
        <Text size="xs" weight="medium">成品目录</Text>
        <Text muted size="xs">{target.folder}</Text>
      </Stack>}
      {supportsLocalReference && <Text muted size="xs">在 Orca 对话中附上参考图和生成指令。</Text>}
      <Actions>
        <Button variant="solid" tone="accent" icon="open-external" disabled={!ready} onPress={() => run(payload)}>在 Orca 打开</Button>
        {api && !api.ready && <Button variant="outline" disabled={pending}
          onPress={() => configure(api.id)}>配置生成 API</Button>}
      </Actions>
    </PanelSection>
  </Stack>
}
