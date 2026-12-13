from __future__ import annotations

from dataclasses import dataclass
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import time
import tomllib
import effort as tuning
from urllib.parse import urlsplit
from uuid import uuid4

from superaris import cli, receiver, runtime, state
from superaris.dependencies import resolve_aris_repo
from superaris.hosts import discover_orca
from superaris.orca import Orca, OrcaError


PANEL = Path(__file__).resolve().parent
OUTPUTS = PANEL.parent
DEFAULT_PROJECT = Path.home() / 'Documents' / 'SuperARIS' / 'Research-Team'
DATA = Path(os.environ['LOCALAPPDATA']) / 'SuperARIS-Orca'
CARDS = Path.home() / '.cc-switch' / 'cc-switch.db'
LOCAL_PROFILES = DATA / 'api-profiles'
ROLES = {'main': '主控', 'engineer': '工程', 'writer': '研究与写作'}
PLUGIN = 'local.superaris-routes'
OFFICIAL = 'native-chatgpt'
GOOGLE_SUBSCRIPTION = 'native-antigravity'
MAIN_DEFAULT_MODEL = 'gpt-6.2-astra'
RELAY = 'https://sub2api.myapizz.xyz/v1'
RELAY_ORIGIN = RELAY.removesuffix('/v1')
RELAY_HEADER = {'x-openai-actor-authorization': 'local-image-extension'}
GEMINI_DEFAULT = 'gemini-4-carbon'
AIPING_ANTHROPIC = 'https://aiping.cn/api/v1/anthropic'
MODEL = re.compile(r'[a-z0-9][a-z0-9._:/-]{0,127}', re.I)
ENDPOINT = re.compile(r'(?:https://[a-z0-9.-]+|http://(?:127\.0\.0\.1|localhost))(?::[0-9]{1,5})?(?:/[a-z0-9._~/-]*)?', re.I)
REASONING_LEVELS = {'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'}
HIDDEN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


@dataclass(frozen=True)
class Profile:
    id: str
    agent: str
    label: str
    endpoint: str
    models: tuple[str, ...]
    digest: str = ''
    auth_field: str = ''
    ready: bool = True
    source: str = 'cc-switch'
    role: str = ''
    effort: str = ''
    context_window: int | None = None
    preset: str = ''

    @property
    def key(self) -> str:
        return f'{self.agent}/{self.preset if self.preset and not self.role else self.id}'


def preset(identifier: str, agent: str, label: str, endpoint: str, model: str, auth: str) -> Profile:
    return Profile(identifier, agent, label, endpoint, (model,) if model else (),
                   auth_field=auth, ready=False, source='preset', preset=identifier)


PRESETS = {
    p.id: p for p in (
        preset('aiping-codex', 'codex', 'AI Ping · Codex', 'https://aiping.cn/api/v1', 'Qwen3.6-Plus', 'OPENAI_API_KEY'),
        preset('aiping-claude', 'claude', 'AI Ping · Claude Code', AIPING_ANTHROPIC, 'MiniMax-M4', 'ANTHROPIC_AUTH_TOKEN'),
        preset('relay-codex', 'codex', '新中转 · Codex', RELAY, 'gpt-6.1-sol', 'OPENAI_API_KEY'),
        preset('relay-claude', 'claude', '新中转 · Claude Code', RELAY, '', 'ANTHROPIC_AUTH_TOKEN'),
        preset('relay-gemini', 'gemini', 'Gemini 中转', RELAY, GEMINI_DEFAULT, 'GEMINI_API_KEY'),
    )
}


def _match_preset(agent: str, endpoint: str) -> str:
    return next((p.id for p in PRESETS.values() if (p.agent, p.endpoint) == (agent, endpoint)), '')


def _database():
    return sqlite3.connect(CARDS.as_uri() + '?mode=ro', uri=True, timeout=2)


def _has_key(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and not value.startswith('REPLACE_WITH_')


def _validate_key(key: str) -> None:
    if not _has_key(key) or len(key) > 4096 or any(char.isspace() or not 33 <= ord(char) <= 126 for char in key):
        raise ValueError('请填入有效的 API Key。更改地址或认证方式时需要重新输入 Key。')


def gemini_base(endpoint: str) -> str:
    return endpoint.removesuffix('/v1beta').removesuffix('/v1')


def resolve_model(agent: str, endpoint: str, model: str) -> str:
    if agent == 'claude' and endpoint == RELAY and model.casefold() == 'opus-5.5':
        return 'claude-opus-5-5'
    if agent != 'gemini':
        return model
    model = model.removeprefix('models/')
    if model.casefold() == 'carbon4' and gemini_base(endpoint) == RELAY_ORIGIN:
        return GEMINI_DEFAULT
    return model


def save_api(name: str, agent: str, endpoint: str, model: str, key: str, auth_field: str = '', *,
             role: str = '', base: Profile | None = None, effort: str = '', context_window: str = '',
             preset_id: str = '') -> str:
    from vault import seal
    name, endpoint, model, key = name.strip(), endpoint.strip().rstrip('/'), model.strip(), key.strip()
    model = resolve_model(agent, endpoint, model)
    if not name or len(name) > 80:
        raise ValueError('请填写供应商名称，最长 80 个字符。')
    if agent not in {'codex', 'claude', 'gemini'} or not MODEL.fullmatch(model):
        raise ValueError('请选择兼容协议并填写有效的模型 ID。')
    if preset_id:
        template = PRESETS.get(preset_id)
        if not template or template.agent != agent or (not role and template.endpoint != endpoint):
            raise ValueError('请选择对应的 API 预设。')
    if agent == 'gemini' and preset_id != 'relay-gemini':
        raise ValueError('请选择 Gemini 中转配置。')
    if not ENDPOINT.fullmatch(endpoint):
        raise ValueError('请填写 HTTPS Base URL，例如 https://aiping.cn/api/v1。本机服务也可用 HTTP。')
    if endpoint.endswith(('/responses', '/chat/completions', '/v1/messages')):
        raise ValueError('请填写 Base URL，去掉末尾的 /responses、/chat/completions 或 /v1/messages。')
    if agent == 'codex':
        auth_field = 'OPENAI_API_KEY'
    elif agent == 'gemini':
        auth_field = 'GEMINI_API_KEY'
    elif auth_field not in {'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN'}:
        auth_field = 'ANTHROPIC_AUTH_TOKEN'
    levels = tuning.levels(agent, model)
    if effort and (effort not in REASONING_LEVELS or (levels or agent != 'codex')
                   and ('off' if effort == 'none' else effort) not in levels):
        raise ValueError('所选模型没有这个推理档位，请改用模型默认或重新选择。')
    if context_window and (agent != 'codex' or not re.fullmatch(r'[0-9]{1,8}', context_window)
                           or not 1024 <= int(context_window) <= 10000000):
        raise ValueError('上下文窗口请输入 1024 至 10000000 之间的整数，单位为 token。')
    if not key and base and base.ready and (base.agent, base.endpoint, base.auth_field) == (agent, endpoint, auth_field):
        key = _secret(base)
    _validate_key(key)
    if role and role not in ROLES:
        raise ValueError('角色无效。')
    identifier = preset_id or 'local-' + uuid4().hex
    if role:
        legacy_id = f'role-{role}'
        current = state.read(LOCAL_PROFILES / f'{legacy_id}.json', {})
        previous_preset = current.get('preset') or _match_preset(current.get('agent'), current.get('endpoint'))
        same_route = current.get('agent') == agent and previous_preset == preset_id
        identifier = legacy_id if not current or same_route or not preset_id else f'{legacy_id}-{preset_id}'
    state.write(LOCAL_PROFILES / f'{identifier}.json', {'name': name, 'agent': agent, 'endpoint': endpoint,
                'model': model, 'auth_field': auth_field, 'ciphertext': seal(key), 'role': role,
                'effort': effort, 'context_window': int(context_window) if context_window else None,
                'preset': preset_id})
    return f'{agent}/{identifier}'


def save_shared(preset_id: str, model: str, key: str, auth: str, *, effort: str = '') -> str:
    template = PRESETS.get(preset_id)
    if not template:
        raise ValueError('请先选择 AI Ping 或新中转的协议。')
    base = next(p for p in profiles() if p.key == template.key)
    return save_api(template.label, template.agent, template.endpoint, model, key, auth,
                    base=base, preset_id=preset_id, effort=effort)


def _local_profiles(include_roles: bool) -> list[Profile]:
    result = []
    for path in sorted(LOCAL_PROFILES.glob('*.json')):
        slot = re.fullmatch(r'role-(main|engineer|writer)(?:-([a-z-]+))?', path.stem)
        private = slot.group(1) if slot else ''
        if private:
            if not include_roles or private not in ROLES:
                continue
        elif path.stem not in PRESETS and not re.fullmatch(r'local-[a-f0-9]{32}', path.stem):
            continue
        try:
            raw = path.read_bytes()
            config = json.loads(raw)
            agent = config['agent']
            endpoint = config['endpoint']
            if agent not in {'codex', 'claude', 'gemini'} or not ENDPOINT.fullmatch(endpoint) or not MODEL.fullmatch(config['model']):
                continue
            if config.get('role', '') != private:
                continue
            preset_id = config.get('preset') or _match_preset(agent, endpoint)
            if slot and slot.group(2) and slot.group(2) != preset_id:
                continue
            template = PRESETS.get(preset_id)
            if not template or template.agent != agent or (not private and endpoint != template.endpoint):
                continue
            label = f'{template.label} · {ROLES[private]}专用' if private else template.label
            model = resolve_model(agent, endpoint, config['model'])
            if preset_id == 'relay-gemini' and not private and model == 'gemini-2.0-flash':
                model = GEMINI_DEFAULT  # Earlier shared preset default, before Gemini became a role option.
            result.append(Profile(path.stem, agent, label, endpoint, (model,),
                                  hashlib.sha256(raw).hexdigest(), config['auth_field'], bool(config['ciphertext']),
                                  'local', private, config.get('effort', ''), config.get('context_window'), preset_id))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return result


def _aiping_cards() -> list[Profile]:
    if not CARDS.is_file():
        return []
    try:
        with _database() as db:
            rows = db.execute("SELECT id, app_type, settings_config, meta FROM providers "
                              "WHERE app_type IN ('codex', 'claude') ORDER BY app_type, sort_index, name").fetchall()
    except sqlite3.Error:
        return []
    result = []
    for identifier, agent, raw, meta in rows:
        try:
            settings = json.loads(raw)
            metadata = json.loads(meta or '{}')
            if agent == 'codex':
                config = tomllib.loads(settings.get('config') or '')
                provider = config.get('model_providers', {}).get(config.get('model_provider'), {})
                if provider.get('wire_api') != 'responses' or metadata.get('apiFormat') in {'openai_chat', 'anthropic'}:
                    continue
                endpoint = provider.get('base_url', '')
                models = [config.get('model')]
                auth_field = 'OPENAI_API_KEY'
                key = (settings.get('auth') or {}).get(auth_field)
            else:
                if metadata.get('apiFormat') not in {None, 'anthropic', 'anthropic_messages'}:
                    continue
                env = settings.get('env', {})
                endpoint = env.get('ANTHROPIC_BASE_URL', '')
                models = [env.get(field) for field in ('ANTHROPIC_MODEL', 'ANTHROPIC_DEFAULT_SONNET_MODEL',
                          'ANTHROPIC_DEFAULT_OPUS_MODEL', 'ANTHROPIC_DEFAULT_HAIKU_MODEL')]
                auth_field = 'ANTHROPIC_AUTH_TOKEN' if env.get('ANTHROPIC_AUTH_TOKEN') else 'ANTHROPIC_API_KEY'
                key = env.get(auth_field)
            endpoint = endpoint.rstrip('/')
            preset_id = _match_preset(agent, endpoint)
            if not preset_id.startswith('aiping-') or not _has_key(key):
                continue
            template = PRESETS[preset_id]
            names = tuple(dict.fromkeys(model for model in models if isinstance(model, str) and MODEL.fullmatch(model)))
            result.append(Profile(identifier, agent, template.label, endpoint, names or template.models,
                                  hashlib.sha256(raw.encode()).hexdigest(), auth_field, preset=preset_id))
        except (ValueError, AttributeError, TypeError):
            continue
    return result


def codex_models(client: Orca, *, timeout: float = 55) -> tuple[str, ...]:
    """Use Orca's active account, which may differ from the desktop Codex account."""
    reply = client.call('agent', 'models', '--agent', 'codex', timeout=timeout)
    rows = reply.get('result', {}).get('models') or []
    return tuple(dict.fromkeys(row['id'] for row in rows if isinstance(row, dict)
                               and isinstance(row.get('id'), str) and MODEL.fullmatch(row['id'])))


def profiles(*, include_roles: bool = False) -> list[Profile]:
    result = [Profile(OFFICIAL, 'codex', 'ChatGPT 官方订阅 · Codex', '官方订阅',
                      ('gpt-5.6-luna', 'gpt-6.3-astra', MAIN_DEFAULT_MODEL, 'gpt-6.2-sol'), source='official')]
    result.append(Profile(GOOGLE_SUBSCRIPTION, 'agy', 'Gemini 官方订阅 · Antigravity', 'Google Antigravity · 官方订阅',
                          ('gemini-4-carbon-high', 'gemini-4-carbon-medium', 'gemini-4-carbon-low',
                           'gemini-4-neon-high', 'gemini-4-neon-medium', 'gemini-4-hydrogen-high'), source='official'))
    local = _local_profiles(include_roles)
    available = sorted(local, key=lambda p: p.id != p.preset) + _aiping_cards()
    for template in PRESETS.values():
        result.append(next((p for p in available if p.preset == template.id and not p.role and p.ready), template))
    return result + [p for p in local if p.role]


def _secret(profile: Profile) -> str:
    if profile.source == 'local':
        from vault import unseal
        raw = (LOCAL_PROFILES / f'{profile.id}.json').read_bytes()
        if hashlib.sha256(raw).hexdigest() != profile.digest:
            raise ValueError('这张 API 卡片已变更，请刷新后重试。')
        return unseal(json.loads(raw)['ciphertext'])
    with _database() as db:
        row = db.execute('SELECT settings_config FROM providers WHERE app_type = ? AND id = ?',
                         (profile.agent, profile.id)).fetchone()
    if not row or hashlib.sha256(row[0].encode()).hexdigest() != profile.digest:
        raise ValueError('卡片已更新，请刷新后重试。')
    settings = json.loads(row[0])
    group = 'auth' if profile.agent == 'codex' else 'env'
    key = settings.get(group, {}).get(profile.auth_field)
    if not _has_key(key):
        raise ValueError('先在 CC Switch 为这张卡片填写 API Key。')
    return key.strip()


def credential_location(profile: Profile) -> Path:
    return LOCAL_PROFILES / f'{profile.id}.json' if profile.source == 'local' else CARDS


def key_fingerprint(secret: str) -> str:
    return hashlib.sha256(secret.encode('utf-8')).hexdigest()[:12]


def validate(profile: Profile, model: str) -> None:
    if not profile.ready:
        raise ValueError(f'{profile.label}缺少 API Key。请先打开 API 配置。')
    if not MODEL.fullmatch(model):
        raise ValueError('请填写有效的模型 ID，例如 gpt-5.6-luna 或 Qwen3.6-Plus。')


def _check_claude_env(project: Path) -> None:
    allowed_roots = [Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude') / 'settings.json',
                     Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'ClaudeCode' / 'managed-settings.json']
    for folder in (project, *project.parents):
        allowed_roots.extend(folder / '.claude' / name for name in ('settings.json', 'settings.local.json'))
    routing_fields = {'ANTHROPIC_BASE_URL', 'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN',
                      'CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY'}
    for path in allowed_roots:
        if path.is_file():
            settings = state.read(path, {})
            if settings.get('apiKeyHelper') or routing_fields.intersection(settings.get('env', {})):
                raise ValueError('现有 Claude Code 配置包含供应商覆盖。可为这个角色选用 Codex 版卡片。')


def _claude_headers(key: str, auth: str) -> dict:
    headers = {'anthropic-version': '2023-06-01'}
    if auth == 'ANTHROPIC_API_KEY':
        headers['x-api-key'] = key
    else:
        headers['Authorization'] = f'Bearer {key}'
    return headers


def relay_models(preset_id: str, key: str, auth: str) -> list[str]:
    if preset_id not in {'relay-codex', 'relay-claude', 'relay-gemini'}:
        raise ValueError('请选择一个新中转协议。')
    card = next(p for p in profiles() if p.preset == preset_id)
    key = key.strip()
    if not key and card.ready and (card.agent != 'claude' or card.auth_field == auth):
        key = _secret(card)
    _validate_key(key)
    if card.agent == 'claude':
        headers = _claude_headers(key, auth)
    elif card.agent == 'gemini':
        headers = {'x-goog-api-key': key}
    else:
        headers = {'Authorization': f'Bearer {key}', **RELAY_HEADER}
    path = '/v1beta/models' if card.agent == 'gemini' else '/v1/models'
    connection = http.client.HTTPSConnection(urlsplit(RELAY).hostname, timeout=20)
    try:
        connection.request('GET', path, headers=headers)
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f'读取模型列表失败。中转返回 HTTP {response.status}。')
        info = json.loads(response.read(2_000_000))
    finally:
        connection.close()
    if card.agent == 'gemini':
        names = (item.get('name', '').removeprefix('models/') for item in info.get('models', []))
    else:
        names = (item.get('id', '') for item in info.get('data', []))
    models = list(dict.fromkeys(model for model in names if isinstance(model, str) and MODEL.fullmatch(model)))
    if not models:
        raise ValueError('中转未返回可用的模型 ID，可以手动填写。')
    return models


def antigravity_disabled(text: str) -> bool:
    return 'this service has been disabled in this account' in ' '.join(text.casefold().split())


def antigravity_model(selection: str) -> tuple[str, str]:
    model, _, effort = selection.rpartition('-')
    return (model, effort) if model and effort in {'low', 'medium', 'high', 'xhigh', 'max'} else (selection, '')


def probe_antigravity(selection: str, prompt: str) -> str:
    binary = shutil.which('agy.exe') or str(Path(os.environ['LOCALAPPDATA']) / 'agy/bin/agy.exe')
    if not Path(binary).is_file():
        raise ValueError('请安装 Google 官方 Antigravity CLI。')
    cwd = DATA / 'probe'
    cwd.mkdir(parents=True, exist_ok=True)
    model, effort = antigravity_model(selection)
    arguments = [binary, '--model', model, '--mode', 'plan', '--output-format', 'json', '--print-timeout', '90s']
    if effort:
        arguments += ['--effort', effort]
    try:
        result = subprocess.run([*arguments, '-p', prompt], cwd=cwd, stdin=subprocess.DEVNULL,
                                capture_output=True, encoding='utf-8', errors='replace', timeout=100, creationflags=HIDDEN)
    except subprocess.TimeoutExpired as error:
        raise ValueError('Antigravity CLI 测试超时。请稍后重试或在原生对话里测试。') from error
    try:
        packet = json.loads(result.stdout)
    except ValueError:
        packet = {}
    packet = packet if isinstance(packet, dict) else {}
    details = ' '.join(str(part or '').casefold() for part in (packet.get('error'), result.stderr))
    if antigravity_disabled(details):
        raise ValueError('官方 Antigravity 返回账号停用提示。请在官方客户端检查账号并使用官方申诉入口。')
    if 'user location is not supported' in details:
        raise ValueError('Google 拒绝了这次 Antigravity CLI 请求（HTTP 400，当前请求所在地区不受支持）。请核对 Google 账号关联地区和 Antigravity 支持地区。')
    if any(word in details for word in ('verification required', 'verification_required', 'validation_required')):
        raise ValueError('Google 要求验证当前账号。请在 Antigravity 的官方 Google 登录页面完成验证。')
    if any(word in details for word in ('authentication required', 'not signed in', 'unauthenticated', 'accounts.google.com/o/oauth')):
        raise ValueError('本机 Antigravity CLI 需要重新登录。请在官方 agy 中完成 Google 登录。')
    if any(word in details for word in ('resource_exhausted', 'rate limit', 'quota exceeded', 'quota exhausted')):
        raise ValueError('Antigravity 官方线路当前触发了额度或速率限制。')
    if any(word in details for word in ('timed out', 'timeout', 'deadline exceeded')):
        raise ValueError('Antigravity CLI 测试超时。请稍后重试或在原生对话里测试。')
    response = packet.get('response')
    if result.returncode == 0 and packet.get('status') == 'SUCCESS' and isinstance(response, str) and response.strip():
        target = f'{model} · {effort}' if effort else model
        return f'Antigravity CLI 已回复（{target}）'
    if any(word in details for word in ('model not found', 'unknown model', 'invalid model', 'invalid effort')):
        raise ValueError(f'Antigravity CLI 未接受模型或推理强度（{selection}）。请核对当前账号的模型列表。')
    raise ValueError('Antigravity CLI 未返回可用的测试回复。可在 Orca 原生对话中单独核对。')


def probe(profile: Profile, model: str) -> str:
    model = resolve_model(profile.agent, profile.endpoint, model)
    validate(profile, model)
    marker = 'SUPERARIS_CONNECTION_OK'
    prompt = f'Reply with exactly {marker}. Do not call tools.'
    if profile.id == GOOGLE_SUBSCRIPTION:
        return probe_antigravity(model, prompt)
    if profile.id == OFFICIAL:
        client = Orca(OUTPUTS)
        if active_codex_account(client):
            if model not in codex_models(client):
                raise ValueError('当前 Orca 托管账号未列出这个模型。请在 Orca 检查该账号的模型权限。')
            return 'Orca 托管账号的模型目录已确认'
        codex = shutil.which('codex.exe') or shutil.which('codex.cmd') or shutil.which('codex')
        if not codex:
            raise ValueError('找不到 Codex CLI。')
        cwd = DATA / 'probe'
        cwd.mkdir(parents=True, exist_ok=True)
        process = subprocess.run([codex, '-c', 'model_provider=openai', '-c', 'forced_login_method=chatgpt',
                                  '-a', 'never', 'exec', '--ignore-user-config', '--ephemeral',
                                  '--skip-git-repo-check', '-s', 'read-only', '-m', model, '--json', prompt],
                                 cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                 encoding='utf-8', errors='replace', timeout=65, creationflags=HIDDEN)
        if process.returncode == 0:
            for line in process.stdout.splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get('type') == 'item.completed' and event.get('item', {}).get('text', '').strip() == marker:
                    return '官方订阅已回复'
        if 'model_not_found' in process.stdout or 'not supported when using Codex' in process.stderr:
            raise ValueError('此次测试使用的 Codex 客户端未获该模型。请核对应用版本和 Orca 的 Codex 登录。')
        raise ValueError('官方订阅未返回测试回复。请核对 Orca 的 Codex 登录和模型。')

    url = urlsplit(profile.endpoint)
    selected = tuning.initial(profile.agent, model, profile.effort)
    if profile.agent == 'codex':
        body = {'model': model, 'input': prompt, 'stream': True, 'store': False, 'max_output_tokens': 128}
        if selected:
            body['reasoning'] = {'effort': 'none' if selected == 'off' else selected}
        path = '/responses'
        headers = {'Accept': 'text/event-stream', 'Authorization': f'Bearer {_secret(profile)}'}
        if profile.endpoint == RELAY:
            headers.update(RELAY_HEADER)
    elif profile.agent == 'gemini':
        url = urlsplit(gemini_base(profile.endpoint))
        path = f'/v1beta/models/{model}:generateContent'
        body = {'contents': [{'parts': [{'text': prompt}]}]}
        if selected and selected != 'off':
            body['generationConfig'] = {'thinkingConfig': {'thinkingLevel': selected.upper()}}
        headers = {'x-goog-api-key': _secret(profile)}
    else:
        if profile.endpoint == RELAY:
            url = urlsplit(RELAY_ORIGIN)
        # A reasoning model can spend the whole response budget before its first text block.
        body = {'model': model, 'messages': [{'role': 'user', 'content': prompt}], 'max_tokens': 1024}
        if selected:
            body.update(thinking={'type': 'adaptive'}, output_config={'effort': selected})
        path = '/v1/messages'
        headers = _claude_headers(_secret(profile), profile.auth_field)
    headers['Content-Type'] = 'application/json'
    connection_type = http.client.HTTPSConnection if url.scheme == 'https' else http.client.HTTPConnection
    connection = connection_type(url.hostname, url.port, timeout=45 if profile.agent == 'claude' else 25)
    try:
        connection.request('POST', url.path + path, body=json.dumps(body).encode(), headers=headers)
        response = connection.getresponse()
        if profile.agent == 'gemini' and response.status in {400, 401, 403, 429, 500, 502, 503}:
            if antigravity_disabled(response.read(200_000).decode('utf-8', errors='replace')):
                raise ValueError('Gemini 中转返回上游账号停用提示。请交由中转商核对上游线路。')
        if profile.agent == 'gemini' and response.status == 404:
            raise ValueError(f'中转返回 HTTP 404，未找到模型 {model} 的接口。请核对该 Key 的模型列表和 Base URL。')
        if profile.agent == 'claude' and response.status == 404:
            try:
                payload = json.loads(response.read(16_384))
            except ValueError:
                payload = {}
            error = payload.get('error') if isinstance(payload, dict) else None
            if isinstance(error, dict) and 'model_not_found' in (error.get('type'), error.get('code')):
                raise ValueError(f'上游返回 HTTP 404，此 Key 的线路未提供模型 {model}。请核对中转的模型列表。')
            raise ValueError(f'Anthropic Messages 返回 HTTP 404（{url.path + path}）。请核对 Base URL 和模型 ID。')
        if profile.agent == 'codex' and profile.endpoint == PRESETS['aiping-codex'].endpoint and response.status == 422:
            try:
                error = json.loads(response.read(16_384))
            except ValueError:
                error = None
            if isinstance(error, dict) and '不支持 responses 接口格式' in str(error.get('msg', '')):
                hint = '请到「媒体生成」选择该模型。' if model == 'Doubao-Seedream-5.5' else (
                    '请到「单独对话」选择 Claude Code · AI Ping 测试该模型。')
                raise ValueError(f'AI Ping 返回 HTTP 422：{model} 在这条线路上不支持 Responses。{hint}')
        if response.status != 200:
            raise ValueError(f'上游返回 HTTP {response.status}。')
        if profile.agent == 'codex':
            text = []
            while line := response.readline(65_536):
                if not line.startswith(b'data: '):
                    continue
                try:
                    event = json.loads(line[6:])
                except ValueError:
                    continue
                name = event.get('type')
                if name == 'response.output_text.delta':
                    text.append(event.get('delta', ''))
                if name in {'response.completed', 'response.failed', 'response.incomplete'}:
                    if name == 'response.completed' and marker in ''.join(text):
                        return 'Responses API 已回复'
                    break
        elif profile.agent == 'gemini':
            data = response.read(100_000).decode('utf-8')
            if antigravity_disabled(data):
                raise ValueError('Gemini 中转返回上游账号停用提示。请交由中转商核对上游线路。')
            result = json.loads(data)
            if any(marker in part.get('text', '') for item in result.get('candidates', [])
                   for part in item.get('content', {}).get('parts', [])):
                return 'Gemini API 已回复'
        else:
            result = json.loads(response.read(100_000))
            if any(marker in item.get('text', '') for item in result.get('content', []) if item.get('type') == 'text'):
                return 'Anthropic API 已回复'
            if result.get('stop_reason') == 'max_tokens':
                raise ValueError('Anthropic 接口已连接，但模型在输出测试正文前达到了生成上限。请再测试一次。')
        raise ValueError('上游未返回完整的测试回复。')
    finally:
        connection.close()


def aris_checkout(project: Path) -> Path:
    configured = os.environ.get('SUPERARIS_ARIS_REPO') or runtime.binding(project).get('aris_repo')
    bundled = OUTPUTS.parent
    if not configured and (bundled / 'tools' / 'skill-groups.tsv').is_file():
        configured = bundled
    return resolve_aris_repo(configured)


def assignments(project: Path, choices: dict[str, tuple[Profile, str]]):
    flags = ['start', str(project), '--host', 'orca', '--aris-repo', str(aris_checkout(project))]
    for role, (profile, model) in choices.items():
        validate(profile, model)
        flags += ['--role', f'{role}={profile.agent}', '--model', f'{role}={model}']
    args = cli.parser().parse_args(flags)
    args.start_arguments = flags[1:]
    return args, cli.make_plan(args)


def view(project: Path, choices: dict[str, tuple[Profile, str]]) -> str:
    lines = [str(project), '']
    for role, (profile, model) in choices.items():
        lines += [f'{ROLES[role]}  ·  {profile.label}', f'    {model or "未填写模型"}   |   {profile.endpoint}']
    return '\n'.join(lines)


def resume(project: Path) -> str:
    args = cli.parser().parse_args(['start', str(project), '--host', 'orca', '--aris-repo', str(aris_checkout(project))])
    args.start_arguments = ['start', str(project)]
    runtime.start(cli.make_plan(args), args)
    receiver.ensure_receiver(project)
    runtime.attach(project)
    return '已打开原 Orca 团队。'


def _ensure_plugin(client: Orca) -> None:
    installed = client.call('plugin', 'list').get('result', {}).get('plugins', [])
    options = (p for p in installed if (p.get('pluginKey') or p.get('key')) == PLUGIN)
    if not any(p.get('status') == 'running' and not p.get('needsReconsent') for p in options):
        raise ValueError('Orca 的 SuperARIS Role Routing 插件未启用。请检查 Orca → Settings → Plugins。')


def active_codex_account(client: Orca) -> str | None:
    accounts = client.call('account', 'list', '--agent', 'codex').get('result', {})
    active = accounts.get('activeAccountIdsByRuntime', {}).get('host', accounts.get('activeAccountId'))
    if active:
        record = next((item for item in accounts.get('accounts', []) if item.get('id') == active), None)
        if record and record.get('managedHomeRuntime', 'host') == 'host' and not record.get('needsSignIn'):
            return active
        raise ValueError('Orca 的 Windows Codex 托管账号需要重新登录。')
    if (accounts.get('systemDefault') or {}).get('authKind') != 'oauth':
        raise ValueError('请在 Orca 登录一个 ChatGPT 账号并选择该账号。')
    return None


def check_official_account(client: Orca, choices: dict) -> None:
    if any(profile.id == OFFICIAL for profile, _ in choices.values()):
        active_codex_account(client)


def start(project: Path, choices: dict[str, tuple[Profile, str]], progress, *, surface: str = 'terminal') -> str:
    import gemini_cli
    import native_chat

    if surface not in {'chat', 'terminal'}:
        raise ValueError('请先选择 Orca 聊天或终端界面。')
    chat = surface == 'chat'
    choices = {role: (profile, resolve_model(profile.agent, profile.endpoint, model))
               for role, (profile, model) in choices.items()}
    credentials = {}
    for role, (profile, model) in choices.items():
        if profile.role and profile.role != role:
            raise ValueError('角色专用 API 仅供对应角色使用。')
        validate(profile, model)
        if profile.source != 'official':
            credentials[role] = {'profile': profile.key, 'fingerprint': key_fingerprint(_secret(profile))}
    if not chat and any(profile.agent == 'claude' for profile, _ in choices.values()):
        _check_claude_env(project)
    if not chat and any(profile.agent == 'gemini' for profile, _ in choices.values()):
        gemini_cli.node_path()
    if not discover_orca()['cli']:
        raise ValueError('找不到 Orca CLI。')
    project.mkdir(parents=True, exist_ok=True)
    with state.launch_lock(project):
        if runtime.binding(project):
            raise ValueError('该目录已有 SuperARIS 团队。请打开原团队，或选新目录启动另一套路由。')
    args, plan = assignments(project, choices)
    client = Orca(project)
    client.ensure_startable(new=True)
    if not chat:
        _ensure_plugin(client)
    check_official_account(client, choices)
    targets = native_chat.prepare(client, choices) if chat else {}
    workspace = client.ensure_workspace()['worktreeId']
    stage = DATA / 'launches'
    stage.mkdir(parents=True, exist_ok=True)
    tickets = []

    def check_route(route, response=None):
        if route.get('chat'):
            result = (response or {}).get('result', {})
            if result.get('worktreeId') != route['workspace'] or result.get('outcome', {}).get('kind') != 'structured':
                raise OrcaError('Orca 未确认此角色在目标工作区的原生聊天。')
            progress(f'{ROLES[route["role"]]} 已打开 Orca 聊天 · {route["provider"]} / {route["model"]}')
            return
        ack_file = stage / (route['ticket'] + '.ack.json')
        if not ack_file.is_file():
            raise OrcaError('Orca 未确认该角色的供应商路由，研究工作包尚未提交。')
        ack = json.loads(ack_file.read_text(encoding='utf-8'))
        expected = {k: route[k] for k in ('workspace', 'role', 'agent', 'provider', 'model')}
        if ack != expected:
            raise OrcaError('Orca 路由回执与角色配置不符，研究工作包尚未提交。')
        progress(f'{ROLES[route["role"]]} 已绑定 {route["provider"]} / {route["model"]}')

    try:
        for item in plan['roles']:
            role = item['role']
            profile, model = choices[role]
            ticket = 'superaris-route-' + uuid4().hex
            path = stage / (ticket + '.json')
            tickets.append(path)
            route = {'workspace': workspace, 'role': role, 'agent': profile.agent, 'model': model,
                     'provider': profile.label, 'ticket': ticket, 'endpoint': profile.endpoint,
                     'effort': profile.effort, 'contextWindow': profile.context_window,
                     'credential': credentials.get(role)}
            if role in targets:
                agent, chat_model, effort = targets[role]
                route.update(chat=True, chat_agent=agent, chat_model=chat_model, chat_effort=effort)
            state.write(path, {**route, 'project': str(project), 'expires': time.time() + 900,
                              'card': None if profile.source == 'official' else profile.id,
                              'digest': profile.digest, 'authField': profile.auth_field,
                              'source': profile.source})
            item['orca_route'] = route
        result = runtime.start(plan, args, route_check=check_route, gemini_launch=gemini_cli.launch_role)
        if not all(result['roles'].get(role, {}).get('provider_route_confirmed') for role in choices):
            raise ValueError('团队没有全部完成供应商绑定。请检查 Orca 中已创建的终端。')
        try:
            receiver.ensure_receiver(project)
        finally:
            runtime.attach(project)
        waiting = [ROLES[role] for role, record in result['roles'].items()
                   if record.get('delivery', {}).get('phase') == 'visible_notice']
        suffix = f' {"、".join(waiting)}的工作包可从 Orca 项目中的通知读取。' if waiting else ''
        return ('已在 Orca 打开三个角色的原生聊天。' if len(targets) == 3 else '三个角色已绑定并在 Orca 启动。') + suffix
    finally:
        for path in tickets:
            path.unlink(missing_ok=True)
            path.with_suffix('.ack.json').unlink(missing_ok=True)
