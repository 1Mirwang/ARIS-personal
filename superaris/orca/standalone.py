"""Launch independent Orca sessions with the selected harness and API card."""

import hashlib
import json
import os
from pathlib import Path
import time
import tomllib
from uuid import uuid4

from superaris import state
from superaris.orca import Orca, OrcaError

import native_chat
import native_relay
import routes


HARNESSES = {'codex': 'Codex', 'claude': 'Claude Code', 'pi': 'Pi'}
CHANNELS = {'official': '官方订阅', 'aiping': 'AI Ping', 'relay': '新中转'}
PROTOCOLS = {'codex': ('codex',), 'claude': ('claude',), 'pi': ('codex', 'claude', 'gemini')}
CLAUDE_AUTH = {'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN'}
CLAUDE_BACKENDS = ('CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY')


def available_profiles(profiles, harness: str, channel: str):
    return [card for card in profiles if card.preset in {f'{channel}-{agent}' for agent in PROTOCOLS[harness]}]


def catalog(profiles):
    return [{'id': harness, 'label': label, 'channels': [
        {'id': channel, 'label': channel_label, 'surfaces': surfaces(harness, channel),
         'profiles': [card.key for card in available_profiles(profiles, harness, channel)]}
        for channel, channel_label in CHANNELS.items()]}
        for harness, label in HARNESSES.items()]


def surfaces(harness, channel):
    return ('chat', 'terminal')


def selection(payload):
    harness, channel = payload.get('harness'), payload.get('channel')
    if harness not in HARNESSES or channel not in CHANNELS:
        raise ValueError('请选择客户端和渠道。')
    model = str(payload.get('model', '')).strip()
    if channel == 'official':
        if model and not routes.MODEL.fullmatch(model):
            raise ValueError('请填写有效的模型 ID。')
        return harness, channel, None, model
    cards = available_profiles(routes.profiles(include_roles=True), harness, channel)
    profile = next((card for card in cards if card.key == payload.get('profile')), None)
    if profile is None:
        raise ValueError('请选择与客户端和渠道匹配的 API 配置。')
    model = routes.resolve_model(profile.agent, profile.endpoint, model)
    routes.validate(profile, model)
    return harness, channel, profile, model


def test(payload):
    _, _, profile, model = selection(payload)
    if profile is None:
        raise ValueError('官方订阅在对应客户端中登录。')
    return routes.probe(profile, model)


def claude_settings(project, profile, model):
    managed = Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'ClaudeCode' / 'managed-settings.json'
    user = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude') / 'settings.json'
    files = [managed, user, *(parent / '.claude' / name
                             for parent in (project, *project.parents)
                             for name in ('settings.json', 'settings.local.json'))]
    keys = CLAUDE_AUTH | {'ANTHROPIC_BASE_URL', *CLAUDE_BACKENDS}
    for path in files:
        settings = state.read(path, {})
        env = settings.get('env', {})
        if not profile or path == managed:
            if settings.get('apiKeyHelper') or any(env.get(key) for key in keys):
                raise ValueError('Claude 的现有设置指定了另一条认证线路，请选择没有供应商覆盖的目录。')
        elif env.get(profile.auth_field):
            raise ValueError('Claude 设置文件已为此协议指定了密钥。可选择其他目录或使用 Pi。')
    if profile is None:
        if any(os.environ.get(key) for key in keys):
            raise ValueError('当前环境有 Claude API 覆盖。请使用 Orca 中的 Claude 官方登录环境。')
        return None
    endpoint = routes.RELAY_ORIGIN if profile.endpoint == routes.RELAY else profile.endpoint
    value = {'apiKeyHelper': '', 'env': {
        'ANTHROPIC_BASE_URL': endpoint, 'ANTHROPIC_MODEL': model,
        'ANTHROPIC_SMALL_FAST_MODEL': model, 'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1',
        **{key: '0' for key in CLAUDE_BACKENDS},
        **{key: '' for key in CLAUDE_AUTH - {profile.auth_field}},
        **{f'ANTHROPIC_DEFAULT_{alias}_MODEL': model for alias in ('SONNET', 'OPUS', 'HAIKU')},
    }}
    digest = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:20]
    path = routes.DATA / 'standalone' / f'claude-{digest}.json'
    if state.read(path) != value:
        state.write(path, value)
    return path


def official_model(client, workspace, harness, model):
    if harness == 'codex':
        routes.check_official_account(client, {'standalone': (next(p for p in routes.profiles() if p.id == routes.OFFICIAL), model)})
        home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
        for path in [home / 'config.toml', *(folder / '.codex' / 'config.toml'
                                           for folder in (client.project, *client.project.parents))]:
            if path.is_file():
                config = tomllib.loads(path.read_text(encoding='utf-8-sig'))
                if config.get('model_provider', 'openai') != 'openai' or config.get('openai_base_url'):
                    raise ValueError('Codex 当前配置指定了 API 线路。请先在 Orca 使用未覆盖供应商的 ChatGPT 配置。')
        return model or routes.MAIN_DEFAULT_MODEL
    if harness == 'claude':
        claude_settings(client.project, None, '')
        return model
    rows = client.call('agent', 'models', '--agent', 'pi', '--worktree', 'id:' + workspace, timeout=55)
    models = [row['id'] for row in rows.get('result', {}).get('models', [])
              if row.get('id', '').startswith('openai-codex/')]
    if not models:
        raise ValueError('请先在 Orca 单独打开 Pi，输入 /login，登录 ChatGPT 的 OpenAI Codex 渠道。')
    requested = model if '/' in model else 'openai-codex/' + model
    if model and requested not in models:
        raise ValueError('Pi 的当前 ChatGPT 订阅未列出该模型。清空模型字段可选用订阅目录中的模型。')
    preferred = 'openai-codex/' + routes.MAIN_DEFAULT_MODEL
    return requested if model else preferred if preferred in models else models[0]


def terminal(client, workspace, profile, model):
    routes._ensure_plugin(client)
    settings = claude_settings(client.project, profile, model) if profile.agent == 'claude' else None
    ticket = 'superaris-route-' + uuid4().hex
    path = routes.DATA / 'launches' / (ticket + '.json')
    proof = path.with_suffix('.ack.json')
    identity = {'workspace': workspace, 'role': 'standalone', 'agent': profile.agent,
                'provider': profile.label, 'model': model}
    state.write(path, {**identity, 'ticket': ticket, 'expires': time.time() + 300,
                       'endpoint': profile.endpoint, 'source': profile.source, 'card': profile.id,
                       'digest': profile.digest, 'authField': profile.auth_field, 'credentialRole': profile.role,
                       'effort': profile.effort, 'contextWindow': profile.context_window,
                       'claudeSettings': settings.name if settings else ''})
    try:
        response = client.call('agent', 'launch', '--agent', profile.agent, '--surface', 'terminal',
                               '--worktree', 'id:' + workspace, '--model', ticket, '--focus', timeout=125)
        if state.read(proof) != identity:
            raise ValueError('Orca 尚未确认该终端使用所选 API。请检查 Orca 的新标签页。')
        return response
    finally:
        path.unlink(missing_ok=True)
        proof.unlink(missing_ok=True)


def launch(project, payload, progress, *, prompt='', title='', on_session=None):
    harness, channel, profile, model = selection(payload)
    available = surfaces(harness, channel)
    mode = payload.get('surface') or available[0]
    if mode not in available:
        raise ValueError('当前 Orca 版本的这条 API 线路需要终端。请选择终端或换一条支持原生对话的线路。')
    if prompt and mode != 'chat':
        raise ValueError('媒体生成需要 Orca 原生对话。请选择支持原生对话的客户端线路。')
    if not project.is_dir():
        raise ValueError('请选择一个已有的工作文件夹。')
    if mode == 'chat' and profile is not None and harness in {'codex', 'claude'}:
        return native_relay.launch(project, profile, model, progress, prompt=prompt, title=title, on_session=on_session)
    client = Orca(project)
    client.ensure_startable(new=True)
    installed = client.call('agent', 'installed').get('result', {}).get('agents', [])
    if not any(agent.get('id') == harness for agent in installed):
        raise ValueError(f'Orca 尚未识别 {HARNESSES[harness]}。')
    progress(f'正在打开 {HARNESSES[harness]} · {CHANNELS[channel]}…')
    workspace = client.ensure_workspace()['worktreeId']
    if mode == 'terminal' and profile is not None and harness != 'pi':
        response = terminal(client, workspace, profile, model)
    else:
        effort = ''
        if profile is not None and harness == 'pi':
            _, model, effort = native_chat.prepare(client, {'standalone': (profile, model)})['standalone']
        else:
            model = official_model(client, workspace, harness, model)
        args = ['agent', 'launch', '--agent', harness, '--surface', mode, '--worktree', 'id:' + workspace, '--focus']
        if model:
            args += ['--model', model]
        if effort:
            args += ['--effort', effort]
        if prompt:
            args += ['--prompt', prompt]
        response = client.call(*args, timeout=125)
    result = response.get('result', {})
    outcome = result.get('outcome', {})
    if result.get('worktreeId') != workspace or outcome.get('kind') != ('structured' if mode == 'chat' else 'terminal'):
        raise ValueError('Orca 未确认所选工作目录或打开方式。请查看 Orca 的新标签页。')
    if on_session and outcome.get('sessionId'):
        on_session(outcome['sessionId'], None)
    if title and outcome.get('sessionId'):
        try:
            client.call('chat', 'rename', '--session', outcome['sessionId'], '--name', title)
        except OrcaError:
            pass  # The chat launch succeeded even if its tab has not been titled yet.
    return f'已打开 {HARNESSES[harness]} · {CHANNELS[channel]}。'
