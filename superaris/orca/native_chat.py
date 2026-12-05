"""Configure Orca's native Codex and Pi chat clients for local SuperARIS routes."""

import hashlib
import os
from pathlib import Path
import shlex
import sys

from superaris import state
from superaris.platform import FileLock
import routes
import claude_route


MODELS = Path(os.environ.get('PI_CODING_AGENT_DIR') or Path.home() / '.pi' / 'agent') / 'models.json'
APIS = {'codex': 'openai-responses', 'claude': 'anthropic-messages', 'gemini': 'google-generative-ai'}
PERMISSIONS = routes.DATA / 'chat-permissions.json'
PERMISSION_MODES = {'inherit', 'ask', 'readonly'}
MINIMAX_M4_LEVELS = {'off': None, 'minimal': None, 'low': 'low', 'medium': 'medium',
                     'high': 'high', 'xhigh': 'xhigh', 'max': 'max'}
CARBON_LEVELS = {'off': None, 'minimal': None, 'low': 'low', 'medium': 'medium',
                 'high': 'high', 'xhigh': None, 'max': None}


def permissions() -> dict[str, str]:
    saved = state.read(PERMISSIONS, None)
    if saved is None:
        return dict.fromkeys(routes.ROLES, 'inherit')
    if not isinstance(saved, dict):
        raise ValueError('聊天权限配置需要是 JSON 对象。')
    values = {role: saved.get(role, 'inherit') for role in routes.ROLES}
    return {role: mode if isinstance(mode, str) and mode in PERMISSION_MODES else 'ask'
            for role, mode in values.items()}


def save_permission(role: str, mode: str) -> dict[str, str]:
    if role not in routes.ROLES or mode not in PERMISSION_MODES:
        raise ValueError('请选择有效角色与工具权限。')
    PERMISSIONS.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(routes.DATA / 'pi-permissions.lock'):
        updated = {**permissions(), role: mode}
        state.write(PERMISSIONS, updated)
    return updated


def install_permissions() -> None:
    source = routes.PANEL / 'pi_permissions.ts'
    installed = MODELS.parent / 'extensions' / 'superaris-permissions.ts'
    content = source.read_bytes()
    if not installed.is_file() or installed.read_bytes() != content:
        installed.parent.mkdir(parents=True, exist_ok=True)
        pending = installed.with_name(f'{installed.name}.{os.getpid()}.tmp')
        pending.write_bytes(content)
        pending.replace(installed)
    PERMISSIONS.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(routes.DATA / 'pi-permissions.lock'):
        if not PERMISSIONS.is_file():
            state.write(PERMISSIONS, permissions())


def reasoning(profile: routes.Profile, model: str) -> tuple[dict, str]:
    if profile.agent == 'gemini' and model.lower() == 'gemini-4-carbon':
        return {'reasoning': True, 'thinkingLevelMap': CARBON_LEVELS}, 'medium'
    effort = {'none': 'off'}.get(profile.effort, profile.effort)
    if profile.agent == 'codex' and model.lower() == 'minimax-m4':
        selected = effort if MINIMAX_M4_LEVELS.get(effort) else 'high'
        return {'reasoning': True, 'thinkingLevelMap': MINIMAX_M4_LEVELS}, selected
    return {'reasoning': bool(effort and effort != 'off')}, effort


def credential_command(profile: routes.Profile, bearer: bool = False) -> str:
    # Pi evaluates credential commands with Git Bash on Windows.
    args = [Path(sys.executable).as_posix(), '-X', 'utf8', '-B', Path(__file__).as_posix(),
            'credential', profile.key, profile.digest]
    if bearer:
        args.append('bearer')
    return '!' + shlex.join(args)


def antigravity_target(client, selection: str) -> tuple[str, str, str]:
    account = client.call('account', 'list', '--agent', 'antigravity').get('result', {})
    if (account.get('chatAgySignedOut') or (account.get('currentAccount') or {}).get('authMethod') != 'consumer'):
        raise ValueError('请在 Orca 的 Antigravity 设置里用 Google 账号登录官方订阅，然后重试。')
    name, _, level = selection.rpartition('-')
    model, effort = (name, level) if level in {'low', 'medium', 'high'} else (selection, '')
    catalog = client.call('agent', 'models', '--agent', 'antigravity').get('result', {}).get('models', [])
    available = next((row for row in catalog if row.get('id') == model), None)
    if available is None or (effort and effort not in {row.get('value') for row in available.get('efforts', [])}):
        raise ValueError(f'Orca 的 Antigravity 原生聊天未列出所选模型或推理强度（{selection}）。')
    return 'antigravity', model, effort


def prepare(client, choices: dict) -> dict[str, tuple[str, str, str]]:
    if any(profile.source != 'official' and not claude_route.applies(role, profile)
           for role, (profile, _) in choices.items()):
        installed = client.call('agent', 'installed').get('result', {}).get('agents', [])
        if not any(item.get('id') == 'pi' for item in installed):
            raise ValueError('Orca 尚未识别 Pi CLI。请通过 Orca 的 Agent 设置检查 Pi。')
        install_permissions()
    bindings, managed = {}, {}
    for role, (profile, model) in choices.items():
        if profile.id == routes.OFFICIAL:
            bindings[role] = ('codex', model, '')
            continue
        if profile.id == routes.GOOGLE_SUBSCRIPTION:
            bindings[role] = antigravity_target(client, model)
            continue
        if claude_route.applies(role, profile):
            claude_route.configure(client.project, profile, model)
            bindings[role] = ('claude', model, 'high')
            continue
        suffix = hashlib.sha256(f'{profile.key}:{profile.digest}:{model}'.encode()).hexdigest()[:16]
        identifier = f'superaris-{role}-{suffix}'
        endpoint = profile.endpoint
        if profile.agent == 'gemini':
            endpoint = routes.gemini_base(endpoint) + '/v1beta'
        elif profile.agent == 'claude' and endpoint == routes.RELAY:
            endpoint = routes.RELAY_ORIGIN
        capability, effort = reasoning(profile, model)
        entry = {'id': model, 'name': model, 'input': ['text'], **capability}
        if profile.context_window is not None:
            entry['contextWindow'] = profile.context_window
        provider = {'name': profile.label, 'baseUrl': endpoint, 'api': APIS[profile.agent],
                    'apiKey': credential_command(profile), 'models': [entry]}
        if profile.agent == 'claude' and profile.auth_field == 'ANTHROPIC_AUTH_TOKEN':
            provider['headers'] = {'Authorization': credential_command(profile, bearer=True)}
        if profile.agent == 'codex' and endpoint == routes.RELAY:
            provider['headers'] = routes.RELAY_HEADER
        managed[identifier] = provider
        bindings[role] = ('pi', f'{identifier}/{model}', effort)
    if managed:
        MODELS.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(routes.DATA / 'pi-models.lock'):
            try:
                config = state.read(MODELS, {'providers': {}})
            except ValueError as error:
                raise ValueError('Pi 的 models.json 需要可直接读取的 JSON，已有配置文件已保留。') from error
            providers = config.get('providers', {})
            if not isinstance(providers, dict):
                raise ValueError('Pi 的 models.json 缺少可合并的 providers 对象。')
            state.write(MODELS, {**config, 'providers': {**providers, **managed}})
    return bindings


def credential(profile_key: str, digest: str, bearer: bool) -> str:
    profile = next((p for p in routes.profiles(include_roles=True)
                    if p.key == profile_key and p.digest == digest and p.ready
                    and p.source != 'official'), None)
    if not profile:
        raise ValueError('SuperARIS Pi provider settings changed. Start a chat with the updated API profile.')
    key = routes._secret(profile)
    return f'Bearer {key}' if bearer else key


if __name__ == '__main__':
    try:
        if len(sys.argv) not in (4, 5) or sys.argv[1] != 'credential':
            raise ValueError('Invalid Pi credential request.')
        sys.stdout.write(credential(sys.argv[2], sys.argv[3], len(sys.argv) == 5 and sys.argv[4] == 'bearer'))
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(str(error))
