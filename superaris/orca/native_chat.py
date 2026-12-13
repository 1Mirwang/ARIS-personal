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
import effort as tuning


MODELS = Path(os.environ.get('PI_CODING_AGENT_DIR') or Path.home() / '.pi' / 'agent') / 'models.json'
APIS = {'codex': 'openai-responses', 'claude': 'anthropic-messages', 'gemini': 'google-generative-ai'}
PERMISSIONS = routes.DATA / 'chat-permissions.json'
PERMISSION_MODES = {'inherit', 'ask', 'readonly'}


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
    return tuning.pi_fields(profile.agent, model), tuning.initial(profile.agent, model, profile.effort)


def refresh_existing():
    """Update only managed Pi capability metadata. Never change session IDs or credentials."""
    if not MODELS.is_file():
        return 0
    with FileLock(routes.DATA / 'pi-models.lock'):
        config = state.read(MODELS, {})
        count = 0
        for name, provider in config.get('providers', {}).items():
            if not name.startswith('superaris-') or not isinstance(provider, dict):
                continue
            if 'native_chat.py credential ' not in str(provider.get('apiKey', '')):
                continue
            agent = next((k for k, api in APIS.items() if api == provider.get('api')), None)
            if not agent:
                continue
            for row in provider.get('models', []):
                if not isinstance(row, dict) or not tuning.levels(agent, row.get('id', '')):
                    continue
                updates = tuning.pi_fields(agent, row['id'])
                if 'compat' in updates:
                    updates['compat'] = {**(row.get('compat') or {}), **updates['compat']}
                if any(row.get(k) != v for k, v in updates.items()):
                    row.update(updates)
                    count += 1
        if count:
            state.write(MODELS, config)
        return count


def chat_endpoint(profile: routes.Profile) -> str:
    if profile.agent == 'gemini':
        return routes.gemini_base(profile.endpoint) + '/v1beta'
    if profile.agent == 'claude' and profile.endpoint == routes.RELAY:
        return routes.RELAY_ORIGIN
    return profile.endpoint


def credential_token(profile: routes.Profile) -> str:
    route = (profile.key, APIS[profile.agent], chat_endpoint(profile), profile.auth_field)
    return 'route-v1-' + hashlib.sha256('\0'.join(route).encode()).hexdigest()


def credential_command(profile: routes.Profile, bearer: bool = False, *, token: str | None = None) -> str:
    # Pi evaluates credential commands with Git Bash on Windows.
    args = [Path(sys.executable).as_posix(), '-X', 'utf8', '-B', Path(__file__).as_posix(),
            'credential', profile.key, token or credential_token(profile)]
    if bearer:
        args.append('bearer')
    return '!' + shlex.join(args)


def provider_headers(profile: routes.Profile, *, token: str | None = None) -> dict:
    if profile.agent == 'claude' and profile.auth_field == 'ANTHROPIC_AUTH_TOKEN':
        return {'Authorization': credential_command(profile, bearer=True, token=token)}
    if profile.agent == 'codex' and chat_endpoint(profile) == routes.RELAY:
        return routes.RELAY_HEADER
    return {}


def antigravity_target(client, selection: str) -> tuple[str, str, str]:
    account = client.call('account', 'list', '--agent', 'antigravity').get('result', {})
    if (account.get('chatAgySignedOut') or (account.get('currentAccount') or {}).get('authMethod') != 'consumer'):
        raise ValueError('请在 Orca 的 Antigravity 设置里用 Google 账号登录官方订阅，然后重试。')
    model, effort = routes.antigravity_model(selection)
    catalog = client.call('agent', 'models', '--agent', 'antigravity').get('result', {}).get('models', [])
    available = next((row for row in catalog if row.get('id') == model), None)
    if available is None or (effort and effort not in {row.get('value') for row in available.get('efforts', [])}):
        raise ValueError(f'Orca 的 Antigravity 原生聊天未列出所选模型或推理强度（{selection}）。')
    return 'antigravity', model, effort


def prepare(client, choices: dict, *, keep_pi: bool = False) -> dict[str, tuple[str, str, str]]:
    direct_claude = {role for role, (profile, model) in choices.items()
                     if not keep_pi and claude_route.native(client, role, profile, model)}
    if any(profile.source != 'official' and role not in direct_claude
           for role, (profile, model) in choices.items()):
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
        if role in direct_claude:
            claude_route.configure(client.project, profile, model)
            bindings[role] = ('claude', model, tuning.initial(profile.agent, model, profile.effort))
            continue
        suffix = hashlib.sha256(f'{profile.key}:{profile.digest}:{model}'.encode()).hexdigest()[:16]
        identifier = f'superaris-{role}-{suffix}'
        capability, effort = reasoning(profile, model)
        inputs = (['text', 'image'] if profile.agent == 'claude' and profile.endpoint == routes.AIPING_ANTHROPIC
                  and model.casefold() == 'glm-5.4' else ['text'])
        entry = {'id': model, 'name': model, 'input': inputs, **capability}
        if profile.context_window is not None:
            entry['contextWindow'] = profile.context_window
        provider = {'name': profile.label, 'baseUrl': chat_endpoint(profile), 'api': APIS[profile.agent],
                    'apiKey': credential_command(profile), 'models': [entry]}
        headers = provider_headers(profile)
        if headers:
            provider['headers'] = headers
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


def legacy_route_matches(profile: routes.Profile, token: str) -> bool:
    if len(token) != 64 or any(char not in '0123456789abcdef' for char in token):
        return False
    # Existing Pi sessions keep their provider ID and the original command.
    # Resolve old tokens only against that command's pinned transport in models.json.
    command = credential_command(profile, token=token)
    providers = state.read(MODELS, {}).get('providers', {})
    if not isinstance(providers, dict):
        return False
    matches = [row for identifier, row in providers.items() if identifier.startswith('superaris-')
               and isinstance(row, dict) and row.get('apiKey') == command]
    expected_headers = provider_headers(profile, token=token)
    return bool(matches) and all(
        row.get('baseUrl') == chat_endpoint(profile) and row.get('api') == APIS[profile.agent]
        and row.get('headers', {}) == expected_headers
        and isinstance(row.get('models'), list)
        and all(isinstance(model, dict) and not {'baseUrl', 'api', 'headers', 'apiKey'}.intersection(model)
                for model in row['models'])
        for row in matches
    )


def credential(profile_key: str, token: str, bearer: bool) -> str:
    profile = next((p for p in routes.profiles(include_roles=True)
                    if p.key == profile_key and p.ready and p.source != 'official'), None)
    if (not profile or (bearer and profile.auth_field != 'ANTHROPIC_AUTH_TOKEN')
            or (token not in (profile.digest, credential_token(profile)) and not legacy_route_matches(profile, token))):
        raise ValueError('SuperARIS API 线路已变更或缺少 Key。请检查 API 配置并应用当前线路。')
    key = routes._secret(profile)
    return f'Bearer {key}' if bearer else key


if __name__ == '__main__':
    try:
        if len(sys.argv) not in (4, 5) or sys.argv[1] != 'credential':
            raise ValueError('Invalid Pi credential request.')
        sys.stdout.write(credential(sys.argv[2], sys.argv[3], len(sys.argv) == 5 and sys.argv[4] == 'bearer'))
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(str(error))
